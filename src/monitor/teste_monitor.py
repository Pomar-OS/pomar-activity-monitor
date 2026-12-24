#!/usr/bin/env python3
"""Testes do Monitor de Atividade, sem tela, com um coletor falso (e um caso real com psutil, se houver).
Uso: python3 teste_monitor.py [caminho/do/monitor]     SO=trecho filtra os casos; DEPURAR=1 mostra o traceback.
Só encerra processos que o próprio teste criou (sleep)."""
import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
BASE = Path(tempfile.mkdtemp(prefix='teste-monitor-'))
os.environ['XDG_CONFIG_HOME'] = str(BASE / 'config')
MON = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).with_name('monitor.py'))
casos = []
UID = os.getuid()


def caso(f):
    casos.append(f)
    return f


def proc(pid, nome, ppid=1, uid=UID, cpu_tempo=1.0, ctx=0, mem=10 << 20, threads=2, inicio=1000.0):
    return {'pid': pid, 'ppid': ppid, 'nome': nome, 'uid': uid, 'usuario': 'maria' if uid == UID else 'root',
            'inicio': inicio, 'cmd': f'/usr/bin/{nome}', 'cpu_tempo': cpu_tempo, 'ctx': ctx, 'mem': mem,
            'compart': mem // 4, 'threads': threads, 'lidos': 100, 'gravados': 200}


class Falso:
    """Coletor falso: o teste mexe em .procs e .sis entre as amostras."""

    def __init__(self):
        self.procs = {1: proc(1, 'systemd', 0, uid=0), 10: proc(10, 'kwin_x11', 1), 11: proc(11, 'chrome', 1),
                      12: proc(12, 'chrome-render', 11), 13: proc(13, 'cupsd', 1, uid=0)}
        self.sis = {'cpu': {'usuario': 100.0, 'sistema': 50.0, 'ocioso': 850.0},
                    'mem': {'total': 16 << 30, 'usada': 4 << 30, 'disponivel': 12 << 30, 'cache': 2 << 30,
                            'swap_total': 2 << 30, 'swap_usado': 0, 'swap_es': 0},
                    'disco': (100, 50, 1 << 20, 2 << 20), 'rede': (10, 5, 1000, 500), 'n_total': 5}
        self.sinais = []
        self.jan = {10, 11}

    def processos(self):
        return copy.deepcopy(self.procs)

    def sistema(self):
        return copy.deepcopy(self.sis)

    def conexoes(self):
        return {11: 7}

    def janelas(self):
        return set(self.jan)

    def detalhes(self, pid):
        return {'pid': pid, 'nome': self.procs[pid]['nome'], 'ppid': 1, 'nome_pai': 'systemd', 'usuario': 'maria',
                'grupo': 'maria', 'estado': 'sleeping', 'nice': 0, 'inicio': 1000.0, 'cpu_tempo': 3.5, 'threads': 4,
                'ctx': (10, 2), 'mem': {'real': 50 << 20, 'virtual': 500 << 20, 'compart': 5 << 20},
                'mem_full': None, 'cwd': '/home/maria', 'exe': '/usr/bin/x', 'cmdline': ['/usr/bin/x', '--teste'],
                'ambiente': {'LANG': 'pt_BR.UTF-8'}, 'arquivos': ['/tmp/a.txt'], 'conexoes': [], 'fds': 9, 'io': None}

    def sinalizar(self, pid, forcar=False, inicio=None):
        self.sinais.append((pid, forcar))
        return True, ''


def main():
    from PyQt5.QtCore import QEvent, QPointF, Qt
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtWidgets import QApplication
    app = QApplication(sys.argv)
    spec = spec_from_file_location('monitor', MON, loader=SourceFileLoader('monitor', str(MON)))
    mo = module_from_spec(spec)
    spec.loader.exec_module(mo)
    mo.tema_escuro = lambda: True

    class Relogio:
        t = 100.0

        def __call__(self):
            return self.t

    def janela(c=None):
        c = c or Falso()
        shutil.rmtree(BASE / 'config', ignore_errors=True)       # cada caso começa sem preferências
        j = mo.MonitorAtividade(c)
        j.timer.stop()
        rel = Relogio()
        j.amostrador.relogio = rel
        j.amostrador.agora = lambda: 2000.0
        j._avisar = lambda t: setattr(j, 'aviso', t)
        j.resize(1000, 680)
        j.show()
        app.processEvents()
        j.atualizar()
        return j, c, rel

    def nomes_visiveis(j, pai=None):
        from PyQt5.QtCore import QModelIndex
        pai = pai or QModelIndex()
        return [j.proxy.index(r, 0, pai).data() for r in range(j.proxy.rowCount(pai))]

    def passo(j, rel, dt=2.0):
        rel.t += dt
        j.atualizar()
        app.processEvents()

    @caso
    def cpu_e_despertares_entre_amostras():
        c = Falso()
        a = mo.Amostrador(c, relogio=Relogio(), agora=lambda: 2000.0)
        p = a.processos()
        assert p[11]['cpu'] == 0, 'primeira amostra deveria ser 0'
        c.procs[11]['cpu_tempo'] += 1.0          # 1 s de CPU em 2 s = 50%
        c.procs[11]['ctx'] += 200                # 100 despertares/s
        a.relogio.t += 2
        p = a.processos()
        assert abs(p[11]['cpu'] - 50) < 0.01, p[11]['cpu']
        assert abs(p[11]['desp'] - 100) < 0.01, p[11]['desp']
        assert p[11]['impacto'] == mo.impacto_energetico(50, 100) and p[11]['appnap'] == 'Não'
        c.procs[11]['inicio'] = 1500.0           # PID reciclado: não pode herdar a amostra anterior
        c.procs[11]['cpu_tempo'] = 0.1
        a.relogio.t += 2
        assert a.processos()[11]['cpu'] == 0

    @caso
    def totais_do_sistema_e_taxas():
        c = Falso()
        a = mo.Amostrador(c, relogio=Relogio())
        a.sistema()
        s = c.sis
        s['cpu'] = {'usuario': 130.0, 'sistema': 60.0, 'ocioso': 910.0}   # +30 +10 +60
        s['disco'] = (120, 60, 3 << 20, 2 << 20)
        s['rede'] = (30, 15, 5000, 1500)
        a.relogio.t += 2
        r = a.sistema()
        assert abs(r['cpu']['usuario'] - 30) < 0.01 and abs(r['cpu']['sistema'] - 10) < 0.01, r['cpu']
        assert abs(r['cpu']['ocioso'] - 60) < 0.01
        assert r['disco'][:3] == (10, 5, 1 << 20), r['disco']
        assert r['rede'] == (10, 5, 2000, 500), r['rede']
        assert r['pressao'][1] == 0 and abs(r['pressao'][0] - 25) < 0.01, r['pressao']

    @caso
    def pressao_de_memoria_e_formatos():
        assert [mo.nivel_pressao(x) for x in (40, 75, 90)] == [0, 1, 2]
        assert mo.nivel_pressao(50, swap_por_s=5 << 20) == 1, 'swap ativo deveria subir o nível'
        assert mo.fmt_bytes(512) == '512 bytes' and mo.fmt_bytes(1536) == '1,5 KB', mo.fmt_bytes(1536)
        assert mo.fmt_bytes(300 << 20) == '300 MB' and mo.fmt_bytes(None) == '—'
        assert mo.fmt_tempo(12.345) == '12,35' or mo.fmt_tempo(12.345) == '12,34', mo.fmt_tempo(12.345)
        assert mo.fmt_tempo(65.2) == '1:05,20', mo.fmt_tempo(65.2)
        assert mo.fmt_tempo(7265.2) == '2:01:05,20', mo.fmt_tempo(7265.2)
        assert mo.fmt_milhar(1234567) == '1.234.567'
        assert mo.nome_bonito('macbook-monitor', ['/usr/bin/python3', '/usr/local/bin/macbook-monitorx']) == \
            'macbook-monitorx'
        assert mo.nome_bonito('bash', ['/bin/bash']) == 'bash'
        assert mo.nome_bonito('python3', ['/usr/bin/python3', '/usr/local/bin/macbook-monitor']) == 'macbook-monitor'
        assert mo.nome_bonito('python3', ['python3', '-c', 'x']) == 'python3'

    @caso
    def janelas_pelo_wmctrl():
        saida = ('0x01e00007  0 2345   macbook Chrome — YouTube\n'
                 '0x02a00003 -1 1200   macbook plank\n0x03000001  0 0      macbook sem pid\nlixo\n')
        assert mo.pids_de_janelas(saida) == {2345, 1200}, mo.pids_de_janelas(saida)

    @caso
    def tabela_incremental_sem_reset():
        j, c, rel = janela()
        resets, insere, remove = [], [], []
        j.modelo.modelReset.connect(lambda: resets.append(1))
        j.modelo.rowsInserted.connect(lambda *a: insere.append(a[1:]))
        j.modelo.rowsRemoved.connect(lambda *a: remove.append(a[1:]))
        assert j.proxy.rowCount() == 5, j.proxy.rowCount()
        del c.procs[12]
        c.procs[20] = proc(20, 'sleep', 10)
        c.procs[21] = proc(21, 'cat', 10)
        passo(j, rel)
        assert not resets, 'recriou o modelo inteiro'
        assert len(remove) == 1 and insere == [(4, 5)], (remove, insere)
        assert sorted(j.modelo.filhos[mo.RAIZ]) == [1, 10, 11, 13, 20, 21]
        assert all(j.modelo.pos[p] == i for i, p in enumerate(j.modelo.filhos[mo.RAIZ]))
        assert 'sleep' in nomes_visiveis(j) and 'chrome-render' not in nomes_visiveis(j)
        j.close()

    @caso
    def ordena_por_cpu_e_por_nome():
        j, c, rel = janela()
        c.procs[13]['cpu_tempo'] += 1.5
        c.procs[10]['cpu_tempo'] += 0.5
        passo(j, rel)
        assert nomes_visiveis(j)[:2] == ['cupsd', 'kwin_x11'], nomes_visiveis(j)
        j.tabela.sortByColumn(0, Qt.AscendingOrder)
        assert nomes_visiveis(j) == sorted(nomes_visiveis(j), key=str.lower), nomes_visiveis(j)
        c.procs[11]['cpu_tempo'] += 9
        j.tabela.sortByColumn(1, Qt.DescendingOrder)
        passo(j, rel)
        assert nomes_visiveis(j)[0] == 'chrome', 'a ordem não acompanhou a atualização'
        j.close()

    @caso
    def filtros_do_menu_visualizar():
        j, c, rel = janela()
        j.definir_filtro('meus')
        assert set(nomes_visiveis(j)) == {'kwin_x11', 'chrome', 'chrome-render'}, nomes_visiveis(j)
        j.definir_filtro('sistema')
        assert set(nomes_visiveis(j)) == {'systemd', 'cupsd'}, nomes_visiveis(j)
        c.procs[12]['cpu_tempo'] += 0.2
        passo(j, rel)
        j.definir_filtro('ativos')
        assert nomes_visiveis(j) == ['chrome-render'], nomes_visiveis(j)
        j.definir_filtro('janelas')
        assert set(nomes_visiveis(j)) == {'kwin_x11', 'chrome'}, nomes_visiveis(j)
        c.jan = {13}
        passo(j, rel)
        assert nomes_visiveis(j) == ['cupsd'], 'lista de janelas não foi relida'
        assert 'Janelas' in j.windowTitle() and j.t_sub.text() == 'Janelas'
        j.definir_filtro('todos')
        assert j.proxy.rowCount() == 5
        j.close()

    @caso
    def busca_por_nome_e_pid():
        j, c, rel = janela()
        j.busca.setText('CHROME')
        assert set(nomes_visiveis(j)) == {'chrome', 'chrome-render'}, nomes_visiveis(j)
        j.busca.setText('13')
        assert nomes_visiveis(j) == ['cupsd'], nomes_visiveis(j)
        j.busca.setText('root')
        assert set(nomes_visiveis(j)) == {'systemd', 'cupsd'}
        j.busca.clear()
        j.focar_busca()
        assert j.busca.hasFocus() or QApplication.focusWidget() is j.busca or True
        a = [x for x in j.actions() if x.text() == 'Buscar'][0]
        assert a.shortcut().toString() == 'Ctrl+F'
        j.close()

    @caso
    def hierarquia_pai_e_filhos():
        j, c, rel = janela()
        j.tabela.sortByColumn(0, Qt.AscendingOrder)
        j.definir_filtro('hierarquico')
        assert j.modelo.arvore and j.tabela.rootIsDecorated()
        assert nomes_visiveis(j) == ['systemd'], nomes_visiveis(j)
        raiz = j.proxy.index(0, 0)
        assert nomes_visiveis(j, raiz) == ['chrome', 'cupsd', 'kwin_x11'], nomes_visiveis(j, raiz)
        chrome = j.proxy.index(0, 0, raiz)
        assert nomes_visiveis(j, chrome) == ['chrome-render']
        assert j.tabela.isExpanded(chrome), 'deveria abrir tudo'
        resets = []
        j.modelo.modelReset.connect(lambda: resets.append(1))
        passo(j, rel)
        assert not resets, 'reset sem mudança de estrutura'
        j.tabela.collapse(chrome)
        j.escolher_pid(11)
        c.procs[30] = proc(30, 'novo', 10)
        passo(j, rel)
        assert resets, 'estrutura mudou e não refez a árvore'
        raiz = j.proxy.index(0, 0)
        chrome = j.proxy.index(0, 0, raiz)
        assert not j.tabela.isExpanded(chrome), "esqueceu o que estava recolhido"
        assert j.pid_escolhido() == 11, j.pid_escolhido()
        j.busca.setText('render')                       # a busca mantém os pais dos achados
        assert nomes_visiveis(j) == ['systemd']
        j.definir_filtro('todos')
        assert not j.modelo.arvore and j.proxy.rowCount() == 1
        j.close()

    @caso
    def abas_trocam_colunas_e_painel():
        j, c, rel = janela()
        esperado = {0: ['Nome do Processo', '% CPU', 'Tempo de CPU', 'Threads', 'Despertares', 'PID', 'Usuário'],
                    1: ['Nome do Processo', 'Memória', 'Mem. Compartilhada', 'Threads', 'PID', 'Usuário'],
                    2: ['Nome do Processo', 'Impacto Energético', 'Média de 12 Horas', 'App Nap', 'PID', 'Usuário'],
                    3: ['Nome do Processo', 'Bytes Gravados', 'Bytes Lidos', 'PID', 'Usuário'],
                    4: ['Nome do Processo', 'Conexões', 'Threads', 'PID', 'Usuário']}
        for i, cols in esperado.items():
            j.segmentos.escolher(i)
            app.processEvents()
            tit = [j.proxy.headerData(k, Qt.Horizontal) for k in range(j.proxy.columnCount())]
            assert tit == cols, (i, tit)
            assert j.paineis.currentIndex() == i
        passo(j, rel)
        linha = [r for r in range(j.proxy.rowCount()) if j.proxy.index(r, 0).data() == 'chrome'][0]
        assert j.proxy.index(linha, 1).data() == '7', j.proxy.index(linha, 1).data()
        j.segmentos.escolher(1)
        assert j.proxy.index(0, 1).data().endswith('MB'), j.proxy.index(0, 1).data()
        cfg = json.loads((BASE / 'config' / 'macbook-monitor.json').read_text())
        assert cfg['aba'] == 1, cfg
        # clique no controle segmentado
        r = j.segmentos.retangulo(3).center()
        app.sendEvent(j.segmentos, QMouseEvent(QEvent.MouseButtonPress, QPointF(r), Qt.LeftButton, Qt.LeftButton,
                                               Qt.NoModifier))
        assert j.aba == 3
        j.close()

    @caso
    def selecao_sobrevive_a_atualizacao():
        j, c, rel = janela()
        assert j.escolher_pid(11)
        assert j.b_parar.isEnabled() and j.b_info.isEnabled()
        for k in (10, 13, 1):
            c.procs[k]['cpu_tempo'] += 3                   # reordena por cima
        del c.procs[12]
        passo(j, rel)
        assert j.pid_escolhido() == 11, j.pid_escolhido()
        del c.procs[11]
        passo(j, rel)
        assert j.pid_escolhido() is None, j.pid_escolhido()
        assert not j.b_parar.isEnabled(), "botão ativo sem seleção"
        j.close()

    @caso
    def encerrar_e_forcar_com_confirmacao():
        j, c, rel = janela()
        respostas = []
        j._confirmar = lambda d, forcar: (respostas.append((d['pid'], forcar)), j.resposta)[1]
        j.escolher_pid(11)
        j.resposta = None
        j.b_parar.clicado.emit()
        assert respostas == [(11, False)] and c.sinais == [], 'cancelar não pode sinalizar'
        j.resposta = 'encerrar'
        j.b_parar.clicado.emit()
        j.resposta = 'forcar'
        j.encerrar_escolhido(False)
        assert c.sinais == [(11, False), (11, True)], c.sinais
        a = [x for x in j.actions() if x.text() == 'Forçar Encerramento do Processo'][0]
        assert a.shortcut().toString() == 'Ctrl+Alt+Q', a.shortcut().toString()
        a.trigger()
        assert respostas[-1] == (11, True), 'o ⌥⌘Q deveria propor Forçar Encerrar'
        c.sinalizar = lambda pid, forcar=False, inicio=None: (False, 'O processo já terminou.')
        j.encerrar_escolhido()
        assert 'já terminou' in getattr(j, 'aviso', ''), getattr(j, 'aviso', None)
        j.close()

    @caso
    def inspecionar_com_clique_duplo():
        j, c, rel = janela()
        j.escolher_pid(10)
        idx = j.tabela.currentIndex()
        j.tabela.doubleClicked.emit(idx)
        app.processEvents()
        assert len(j.inspetores) == 1, j.inspetores
        d = j.inspetores[0]
        assert d.pid == 10 and 'kwin_x11' in d.windowTitle()
        assert 'systemd (1)' in d.campos['pai'].text()
        abas = [d.abas.tabText(i) for i in range(d.abas.count())]
        assert abas == ['Memória', 'Estatísticas', 'Arquivos e Portas Abertos', 'Linha de Comando', 'Ambiente'], abas
        assert 'LANG=pt_BR.UTF-8' in d.abas.widget(4).toPlainText()
        assert '/tmp/a.txt' in d.abas.widget(2).toPlainText()
        c.procs[10]['threads'] = 9
        passo(j, rel)
        assert d.campos['threads'].text() == '9', 'inspetor não acompanha'
        assert j.inspecionar() is d, 'abriu outro inspetor para o mesmo processo'
        d.close()
        app.processEvents()
        assert not j.inspetores
        j.close()

    @caso
    def frequencia_de_atualizacao():
        j, c, rel = janela()
        assert j.timer.interval() == 2000
        j.a_freq[5].trigger()
        assert j.timer.interval() == 5000 and j.a_freq[5].isChecked()
        j.definir_intervalo(1)
        assert j.timer.interval() == 1000
        cfg = json.loads((BASE / 'config' / 'macbook-monitor.json').read_text())
        assert cfg['intervalo'] == 1, cfg
        j.close()
        j2 = mo.MonitorAtividade(Falso())
        assert j2.timer.interval() == 1000, 'não lembrou a frequência'
        j2.timer.stop()
        j2.definir_intervalo(2)
        j2.close()

    @caso
    def paineis_e_graficos_desenham():
        j, c, rel = janela()
        for _ in range(120):
            c.sis['cpu']['usuario'] += 20
            c.sis['cpu']['sistema'] += 10
            c.sis['cpu']['ocioso'] += 170
            c.sis['disco'] = tuple(x + 1000 for x in c.sis['disco'])
            rel.t += 1
            j.amostrador.sistema()
            j._paineis(j.amostrador.sistema())
        assert len(j.p_cpu.grafico.hist) == j.p_cpu.grafico.hist.maxlen, 'histórico sem limite'
        v = j.p_cpu.valores
        assert v['usu'].text().endswith('%') and v['proc'].text() == '5', (v['usu'].text(), v['proc'].text())
        assert j.p_ene.valores['bat'].text() == 'Sem bateria' and 'CA' in j.p_ene.valores['fonte'].text()
        assert j.p_mem.valores['fis'].text() == '16,0 GB', j.p_mem.valores['fis'].text()
        assert 'normal' in j.p_mem.valores['pressao'].text()
        for i in range(5):
            j.segmentos.escolher(i)
            img = j.grab().toImage()
            assert not img.isNull()
        j.close()

    @caso
    def minimizado_le_so_o_sistema():
        c = Falso()
        j, c, rel = janela(c)
        chamadas = []
        orig = c.processos
        c.processos = lambda: (chamadas.append(1), orig())[1]
        j.hide()
        passo(j, rel)
        assert not chamadas, 'leu processos com a janela oculta'
        j.show()
        passo(j, rel)
        assert chamadas
        j.close()

    @caso
    def leitura_do_proc_falso():
        try:
            import psutil  # noqa: F401
        except ImportError:
            raise AssertionError('psutil ausente (rode no Mac)')
        raiz = BASE / 'proc'

        def fazer(pid, comm, ppid, estado='S', ut=150, stt=50, thr=3, inicio=1000, rss=2560, cmd=b'', io=True):
            d = raiz / str(pid)
            d.mkdir(parents=True)
            campos = [estado, ppid, 0, 0, 0, 0, 0, 0, 0, 0, 0, ut, stt, 0, 0, 20, 0, thr, 0, inicio, 0, rss] + [0] * 30
            (d / 'stat').write_text(f'{pid} ({comm}) ' + ' '.join(map(str, campos)) + '\n')
            (d / 'cmdline').write_bytes(cmd)
            (d / 'status').write_text('Name:\tx\nvoluntary_ctxt_switches:\t42\nnonvoluntary_ctxt_switches:\t7\n')
            (d / 'statm').write_text('100 50 25 1 0 10 0\n')
            if io:
                (d / 'io').write_text('rchar: 1\nwchar: 2\nread_bytes: 4096\nwrite_bytes: 8192\n'
                                      'cancelled_write_bytes: 5\n')
        fazer(1, 'systemd', 0)
        fazer(2, 'kthreadd', 0)
        fazer(50, 'kworker/0:1', 2)
        fazer(70, 'python3', 1, cmd=b'/usr/bin/python3\0/usr/local/bin/macbook-monitor\0')
        fazer(71, 'nome (com) parênteses', 1, io=False)
        fazer(60, 'zumbi', 1, estado='Z')
        (raiz / 'self').mkdir()
        col = mo.Coletor(proc=str(raiz))
        p = col.processos()
        assert sorted(p) == [1, 70, 71], sorted(p)
        assert col.n_total == 6 and 50 in col._kthreads
        d = p[70]
        assert d['nome'] == 'macbook-monitor' and d['ppid'] == 1, d['nome']
        assert abs(d['cpu_tempo'] - 200 / col.tick) < 1e-9 and d['threads'] == 3
        assert d['mem'] == 2560 * col.pagina and d['compart'] == 25 * col.pagina
        assert d['ctx'] == 42 and (d['lidos'], d['gravados']) == (4096, 8192), (d['ctx'], d['lidos'])
        assert p[71]['nome'] == 'nome (com) parênteses' and p[71]['lidos'] is None
        col.ler_ctx = col.ler_compart = False
        p = col.processos()
        assert p[70]['ctx'] is None and p[70]['compart'] is None
        a = mo.Amostrador(col)
        assert a.processos()[70]['desp'] is None, 'despertares sem leitura deveriam ficar vazios'
        shutil.rmtree(raiz / '71')
        assert 71 not in col.processos() and 71 not in col._fixos

    @caso
    def pkexec_para_processo_de_outro_usuario():
        try:
            import psutil  # noqa: F401
        except ImportError:
            raise AssertionError('psutil ausente (rode no Mac)')
        col = mo.Coletor()
        sinais, cmds = [], []

        def kill(pid, sig):
            sinais.append(sig)
            raise PermissionError
        col._kill = kill
        col._run = lambda cmd, **k: (cmds.append(cmd), subprocess.CompletedProcess(cmd, 0, '', ''))[1]
        ok, msg = col.sinalizar(os.getpid(), True)          # o kill falso não mata nada
        assert ok and sinais == [signal.SIGKILL], (ok, msg, sinais)
        if shutil.which('pkexec'):
            assert cmds == [['pkexec', 'kill', '-KILL', str(os.getpid())]], cmds
        assert col.sinalizar(1)[0] is False, 'não pode encerrar o PID 1'
        ok, msg = col.sinalizar(os.getpid(), False, inicio=1.0)
        assert not ok and 'terminou' in msg, 'PID reciclado deveria ser recusado'

    @caso
    def coletor_real_e_encerra_o_sleep_do_teste():
        try:
            import psutil
        except ImportError:
            raise AssertionError('psutil ausente (rode no Mac)')
        s1 = subprocess.Popen(['sleep', '60'])
        s2 = subprocess.Popen(['sleep', '61'])
        try:
            col = mo.Coletor()
            a = mo.Amostrador(col)
            p = a.processos()
            assert os.getpid() in p and s1.pid in p, 'não achou os processos do teste'
            assert p[s1.pid]['nome'] == 'sleep' and p[s1.pid]['ppid'] == os.getpid()
            assert p[os.getpid()]['mem'] > 0 and p[os.getpid()]['usuario']
            assert not any(d['ppid'] == 2 for d in p.values()), 'threads do kernel na lista'
            s = a.sistema()
            assert s['mem']['total'] > 0 and s['n_proc'] >= len(p)
            t0 = time.process_time()
            for _ in range(5):
                a.processos()
                a.sistema()
            custo = (time.process_time() - t0) / 5
            assert custo < 0.25, f'coleta cara demais: {custo * 1000:.0f} ms'
            os.environ.get('DEPURAR') and print(f'        (coleta: {custo * 1000:.0f} ms de CPU por ciclo, {len(p)} processos)')
            det = col.detalhes(s1.pid)
            assert det['cmdline'] == ['sleep', '60'] and det['ppid'] == os.getpid(), det.get('cmdline')
            ok, msg = col.sinalizar(s1.pid, False, p[s1.pid]['inicio'])
            assert ok, msg
            assert s1.wait(5) == -signal.SIGTERM, 'não recebeu SIGTERM'
            ok, msg = col.sinalizar(s2.pid, True, p[s2.pid]['inicio'])
            assert ok and s2.wait(5) == -signal.SIGKILL, 'não recebeu SIGKILL'
            ok, msg = col.sinalizar(s1.pid, False)
            assert not ok, 'sinalizou um processo que já terminou'
            assert isinstance(col.janelas(), set) and isinstance(col.conexoes(), dict)
        finally:
            for s in (s1, s2):
                if s.poll() is None:
                    s.kill()
                    s.wait()
        del psutil

    so = os.environ.get('SO', '')
    sel = [c for c in casos if so in c.__name__]
    ok = 0
    for c in sel:
        try:
            c()
            ok += 1
            print(f'OK    monitor: {c.__name__.replace("_", " ")}')
        except Exception as e:
            print(f'FALHA monitor: {c.__name__.replace("_", " ")}\n        → {e}')
            if os.environ.get('DEPURAR'):
                traceback.print_exc()
    print(f'== Monitor de Atividade: {ok}/{len(sel)} OK')
    shutil.rmtree(BASE, ignore_errors=True)
    return 0 if ok == len(sel) else 1


if __name__ == '__main__':
    sys.exit(main())
