#!/usr/bin/env python3
"""Monitor de Atividade: processos e uso do sistema no estilo do Activity Monitor do macOS.

- Abas CPU | Memória | Energia | Disco | Rede, cada uma com a tabela de processos e o painel de baixo
  (CPU com o gráfico vermelho/azul, Pressão de Memória verde/amarela/vermelha, E/S de disco e de rede).
- Visualizar: Todos os Processos, Todos os Processos Hierarquicamente, Meus Processos, Processos do Sistema,
  Processos Ativos e Janelas (wmctrl -lp); Frequência de Atualização 1, 2 ou 5 s.
- ✕ Encerrar (SIGTERM) / Forçar Encerrar (SIGKILL), com confirmação; processos de outro usuário via pkexec.
- ⓘ Inspecionar (⌘I ou clique duplo): pai, usuário, CPU, memória, threads, arquivos, linha de comando e ambiente.
- ⌘F busca; ⌥⌘Q força o encerramento do processo escolhido.
- Leve: a coleta fica no Coletor (psutil), as taxas no Amostrador e a tabela é um modelo atualizado
  por linhas (sem recriar widgets). Minimizado, só os totais do sistema são lidos.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import deque

from PyQt5.QtCore import (QAbstractItemModel, QEvent, QModelIndex, QPointF, QRectF, QSize,
                          QTimer, Qt, pyqtSignal)
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PyQt5.QtWidgets import (QAbstractItemView, QAction, QActionGroup, QApplication, QDialog, QFormLayout, QFrame,
                             QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
                             QPlainTextEdit, QPushButton, QStackedWidget, QStyle, QStyledItemDelegate, QTabWidget, QTreeView, QVBoxLayout, QWidget)

__version__ = '1.0.0'
AZUL = QColor(10, 132, 255)
VERMELHO = QColor(255, 59, 48)
VERDE = QColor(52, 199, 89)
AMARELO = QColor(255, 204, 0)
RAIZ = -1
SERVIDOR = f'macbook-monitor-{os.getuid()}'

# chave: (título, numérico)
COLUNAS = {
    'nome': ('Nome do Processo', False), 'cpu': ('% CPU', True), 'tempo': ('Tempo de CPU', True),
    'threads': ('Threads', True), 'desp': ('Despertares', True), 'pid': ('PID', True), 'usuario': ('Usuário', False),
    'mem': ('Memória', True), 'compart': ('Mem. Compartilhada', True), 'impacto': ('Impacto Energético', True),
    'media': ('Média de 12 Horas', True), 'appnap': ('App Nap', False), 'gravados': ('Bytes Gravados', True),
    'lidos': ('Bytes Lidos', True), 'conex': ('Conexões', True),
}
ABAS = [('CPU', ['nome', 'cpu', 'tempo', 'threads', 'desp', 'pid', 'usuario'], 'cpu'),
        ('Memória', ['nome', 'mem', 'compart', 'threads', 'pid', 'usuario'], 'mem'),
        ('Energia', ['nome', 'impacto', 'media', 'appnap', 'pid', 'usuario'], 'impacto'),
        ('Disco', ['nome', 'gravados', 'lidos', 'pid', 'usuario'], 'gravados'),
        ('Rede', ['nome', 'conex', 'threads', 'pid', 'usuario'], 'conex')]
FILTROS = [('todos', 'Todos os Processos'), ('hierarquico', 'Todos os Processos, Hierarquicamente'),
           ('meus', 'Meus Processos'), ('sistema', 'Processos do Sistema'), ('ativos', 'Processos Ativos'),
           ('janelas', 'Janelas')]
NOME_FILTRO = dict(FILTROS)


_TEMA = [0.0, None]


def tema_escuro():
    """Relido no máximo a cada 2 s: é consultado em toda pintura."""
    agora = time.monotonic()
    if _TEMA[1] is None or agora - _TEMA[0] > 2:
        try:
            with open(os.path.expanduser('~/.config/macbook-aparencia')) as f:
                v = f.read().strip() == 'escuro'
        except OSError:
            v = QApplication.palette().color(QPalette.Window).lightness() < 128
        _TEMA[:] = [agora, v]
    return _TEMA[1]


def cores():
    if tema_escuro():
        return {'fundo': QColor(30, 30, 32), 'barra': QColor(44, 44, 47), 'painel': QColor(38, 38, 41),
                'texto': QColor(240, 240, 242), 'sub': QColor(160, 160, 166), 'linha': QColor(255, 255, 255, 22),
                'sel': QColor(255, 255, 255, 30), 'zebra': QColor(255, 255, 255, 8), 'graf': QColor(0, 0, 0, 90),
                'seg': QColor(255, 255, 255, 22), 'seg_on': QColor(99, 99, 102)}
    return {'fundo': QColor(255, 255, 255), 'barra': QColor(242, 242, 244), 'painel': QColor(246, 246, 248),
            'texto': QColor(28, 28, 30), 'sub': QColor(110, 110, 115), 'linha': QColor(0, 0, 0, 30),
            'sel': QColor(0, 0, 0, 22), 'zebra': QColor(0, 0, 0, 9), 'graf': QColor(255, 255, 255),
            'seg': QColor(0, 0, 0, 16), 'seg_on': QColor(255, 255, 255)}


def css(c):
    return f'rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})'


def pasta_config():
    return os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')


# ---------------------------------------------------------------- formatação
def fmt_bytes(n):
    if n is None:
        return '—'
    n = float(n)
    for u in ('bytes', 'KB', 'MB', 'GB', 'TB'):
        if abs(n) < 1024 or u == 'TB':
            if u == 'bytes':
                return f'{n:.0f} bytes'
            return (f'{n:.1f} {u}' if n < 100 else f'{n:.0f} {u}').replace('.', ',')
        n /= 1024


def fmt_tempo(s):
    """Como o Mac: 12,34 · 1:05,20 · 2:01:05,20."""
    if s is None:
        return '—'
    h, r = divmod(float(s), 3600)
    m, seg = divmod(r, 60)
    if h:
        return f'{int(h)}:{int(m):02d}:{seg:05.2f}'.replace('.', ',')
    if m:
        return f'{int(m)}:{seg:05.2f}'.replace('.', ',')
    return f'{seg:.2f}'.replace('.', ',')


def fmt_num(v, casas=1):
    if v is None:
        return '—'
    return f'{v:.{casas}f}'.replace('.', ',')


def fmt_milhar(v):
    if v is None:
        return '—'
    return f'{int(v):,}'.replace(',', '.')


def formatar(chave, v):
    if chave in ('mem', 'compart', 'gravados', 'lidos'):
        return fmt_bytes(v)
    if chave == 'tempo':
        return fmt_tempo(v)
    if chave in ('cpu', 'impacto', 'media'):
        return fmt_num(v)
    if chave in ('threads', 'pid', 'conex', 'desp'):
        return '—' if v is None else str(int(round(v)))
    return '' if v is None else str(v)


def valor_ordem(chave, d):
    v = d.get(chave)
    if COLUNAS[chave][1]:
        return -1 if v is None else v
    return (v or '').lower()


def nivel_pressao(pct, swap_por_s=0):
    """0 verde, 1 amarelo, 2 vermelho. Troca ativa com o swap sobe um nível."""
    n = 0 if pct < 70 else (1 if pct < 85 else 2)
    if swap_por_s > 1024 * 1024:
        n = min(2, n + 1)
    return n


def impacto_energetico(cpu, desp_s):
    """Estimativa no estilo do Mac: a CPU pesa quase tudo; despertares somam um pouco."""
    return round(cpu * 0.9 + desp_s * 0.01, 1)


def pids_de_janelas(texto):
    """Saída do `wmctrl -lp` → conjunto de PIDs com janela."""
    pids = set()
    for linha in texto.splitlines():
        partes = linha.split(None, 4)
        if len(partes) >= 3 and partes[2].isdigit() and int(partes[2]) > 0:
            pids.add(int(partes[2]))
    return pids


def nome_bonito(nome, cmd):
    """O comm do Linux corta em 15 letras; o caminho do executável (ou do script) tem o nome inteiro."""
    if nome.startswith('python') and len(cmd) > 1 and not cmd[1].startswith('-'):
        return os.path.basename(cmd[1])                  # scripts: o nome do script, não "python3"
    if len(nome) >= 15 and cmd:
        for a in cmd[:2]:
            b = os.path.basename(a.split(' ')[0])
            if b.startswith(nome):
                return b
    return nome


def aceita(d, filtro, busca, uid, janelas):
    if filtro == 'meus' and d.get('uid') != uid:
        return False
    if filtro == 'sistema' and not (d.get('uid', 0) < 1000 or d.get('uid') == 65534):
        return False
    if filtro == 'ativos' and not (d.get('cpu') or 0) > 0:
        return False
    if filtro == 'janelas' and d.get('pid') not in janelas:
        return False
    if busca:
        b = busca.lower().strip()
        return b in (d.get('nome') or '').lower() or str(d.get('pid')).startswith(b) or \
            b == (d.get('usuario') or '').lower()
    return True


# ---------------------------------------------------------------- coleta (psutil)
class Coletor:
    """Lê processos e totais com o psutil. Os testes trocam por um falso com os mesmos métodos."""

    def __init__(self, proc='/proc'):
        import psutil
        self.ps = psutil
        self.proc = proc
        self.uid = os.getuid()
        self.n_total = 0
        self.tick = os.sysconf('SC_CLK_TCK')
        self.pagina = os.sysconf('SC_PAGE_SIZE')
        self.boot = psutil.boot_time()
        self._kthreads = set()
        self._fixos = {}            # pid → nome, usuário, uid, início, cmd (não mudam)
        self._io_negado = set()
        self._io = {}               # pid → (lidos, gravados) da última leitura
        # A janela liga só o que a aba visível mostra: cada um custa um arquivo a mais por processo.
        self.ler_io = True          # Disco
        self.ler_ctx = True         # CPU e Energia (despertares)
        self.ler_compart = True     # Memória
        self._usuarios = {}
        self._kill = os.kill
        self._run = subprocess.run

    def _usuario(self, uid):
        if uid not in self._usuarios:
            try:
                import pwd
                self._usuarios[uid] = pwd.getpwuid(uid).pw_name
            except (KeyError, ImportError):
                self._usuarios[uid] = str(uid)
        return self._usuarios[uid]

    @staticmethod
    def _ler(caminho):
        with open(caminho, 'rb') as f:
            return f.read()

    def processos(self):
        """Lê o /proc direto (o psutil gastava ~35 ms por ciclo no Mac; assim são poucos ms).
        Por processo: stat sempre; status, statm e io só quando a aba precisa."""
        res, vivos = {}, set()
        ler = self._ler
        base = self.proc
        for nome in os.listdir(base):
            if not nome.isdigit():
                continue
            pid = int(nome)
            vivos.add(pid)
            if pid in self._kthreads:
                continue
            dirp = f'{base}/{nome}'
            try:
                st = ler(dirp + '/stat')
                fecha = st.rfind(b')')
                c = st[fecha + 2:].split()
                if c[0] in (b'Z', b'X'):                          # zumbi: já terminou
                    continue
                ppid = int(c[1])
                if pid == 2 or ppid == 2:                         # threads do kernel: o Mac também não lista
                    self._kthreads.add(pid)
                    continue
                inicio = round(self.boot + int(c[19]) / self.tick, 2)
                f = self._fixos.get(pid)
                if f is None or f['inicio'] != inicio:
                    uid = os.stat(dirp).st_uid
                    try:
                        cmd = [a.decode('utf-8', 'replace') for a in ler(dirp + '/cmdline').split(b'\0') if a]
                    except OSError:
                        cmd = []
                    comm = st[st.find(b'(') + 1:fecha].decode('utf-8', 'replace')
                    f = self._fixos[pid] = {'nome': nome_bonito(comm, cmd), 'uid': uid, 'inicio': inicio,
                                            'usuario': self._usuario(uid), 'cmd': ' '.join(cmd)}
                    self._io_negado.discard(pid)
                    self._io.pop(pid, None)
                ctx = compart = None
                if self.ler_ctx:
                    s = ler(dirp + '/status')
                    i = s.find(b'\nvoluntary_ctxt_switches:')
                    if i >= 0:
                        ctx = int(s[i + 25:s.find(b'\n', i + 25)])
                if self.ler_compart:
                    compart = int(ler(dirp + '/statm').split()[2]) * self.pagina
                io = self._io.get(pid)
                if pid not in self._io_negado and (self.ler_io or io is None):
                    try:
                        t = ler(dirp + '/io')
                        a = t.find(b'\nread_bytes:')
                        b = t.find(b'\nwrite_bytes:')
                        io = self._io[pid] = (int(t[a + 12:t.find(b'\n', a + 12)]),
                                              int(t[b + 13:t.find(b'\n', b + 13)]))
                    except OSError:                               # de outro usuário: só o root lê
                        self._io_negado.add(pid)
                d = dict(f)
                d.update(pid=pid, ppid=ppid, cpu_tempo=(int(c[11]) + int(c[12])) / self.tick,
                         threads=int(c[17]), mem=int(c[21]) * self.pagina, compart=compart, ctx=ctx,
                         lidos=io[0] if io else None, gravados=io[1] if io else None)
                res[pid] = d
            except (OSError, ValueError, IndexError):
                continue                                          # terminou no meio da leitura
        self.n_total = len(vivos)
        for cache in (self._fixos, self._io):
            for pid in list(cache):
                if pid not in vivos:
                    del cache[pid]
        self._kthreads &= vivos
        self._io_negado &= vivos
        return res

    def sistema(self):
        ps = self.ps
        ct = ps.cpu_times()
        vm, sw = ps.virtual_memory(), ps.swap_memory()
        d = ps.disk_io_counters()
        rede = [0, 0, 0, 0]
        for nic, n in ps.net_io_counters(pernic=True).items():
            if nic != 'lo':
                for i, v in enumerate((n.packets_recv, n.packets_sent, n.bytes_recv, n.bytes_sent)):
                    rede[i] += v
        return {
            'cpu': {'usuario': ct.user + ct.nice,
                    'sistema': ct.system + getattr(ct, 'irq', 0) + getattr(ct, 'softirq', 0),
                    'ocioso': ct.idle + getattr(ct, 'iowait', 0)},
            'mem': {'total': vm.total, 'usada': vm.total - vm.available, 'disponivel': vm.available,
                    'cache': getattr(vm, 'cached', 0) + getattr(vm, 'buffers', 0),
                    'swap_total': sw.total, 'swap_usado': sw.used, 'swap_es': sw.sin + sw.sout},
            'disco': (d.read_count, d.write_count, d.read_bytes, d.write_bytes) if d else (0, 0, 0, 0),
            'rede': tuple(rede),
            'n_total': self.n_total,
        }

    def conexoes(self):
        res = {}
        try:
            for c in self.ps.net_connections('inet'):
                if c.pid:
                    res[c.pid] = res.get(c.pid, 0) + 1
        except (self.ps.AccessDenied, OSError):
            pass
        return res

    def janelas(self):
        if not shutil.which('wmctrl'):
            return set()
        try:
            r = self._run(['wmctrl', '-lp'], capture_output=True, text=True, timeout=2)
            return pids_de_janelas(r.stdout)
        except (OSError, subprocess.SubprocessError):
            return set()

    def detalhes(self, pid):
        ps = self.ps
        p = ps.Process(pid)
        out = {'pid': pid}

        def ler(chave, f):
            try:
                out[chave] = f()
            except ps.AccessDenied:
                out[chave] = None
            except (ps.ZombieProcess, OSError):
                out[chave] = None

        with p.oneshot():
            out['nome'] = nome_bonito(p.name(), self._fixos.get(pid, {}).get('cmd', '').split(' '))
            out['ppid'] = p.ppid()
            try:
                out['nome_pai'] = ps.Process(out['ppid']).name() if out['ppid'] else ''
            except ps.Error:
                out['nome_pai'] = ''
            out['usuario'] = self._usuario(p.uids().real)
            try:
                import grp
                out['grupo'] = grp.getgrgid(p.gids().real).gr_name
            except (KeyError, ImportError):
                out['grupo'] = str(p.gids().real)
            ler('estado', p.status)
            ler('nice', p.nice)
            ler('inicio', p.create_time)
            ct = p.cpu_times()
            out['cpu_tempo'] = ct.user + ct.system
            out['threads'] = p.num_threads()
            c = p.num_ctx_switches()
            out['ctx'] = (c.voluntary, c.involuntary)
            mi = p.memory_info()
            out['mem'] = {'real': mi.rss, 'virtual': mi.vms, 'compart': getattr(mi, 'shared', None)}
            ler('mem_full', lambda: p.memory_full_info()._asdict())
            ler('cwd', p.cwd)
            ler('exe', p.exe)
            ler('cmdline', p.cmdline)
            ler('ambiente', p.environ)
            ler('arquivos', lambda: [f.path for f in p.open_files()])
            ler('conexoes', lambda: [f'{c.type.name if hasattr(c.type, "name") else c.type} '
                                     f'{c.laddr.ip if c.laddr else ""}:{c.laddr.port if c.laddr else ""} → '
                                     f'{c.raddr.ip + ":" + str(c.raddr.port) if c.raddr else "*"} {c.status}'
                                     for c in p.connections('inet')])
            ler('fds', p.num_fds)
            ler('io', lambda: p.io_counters()._asdict())
        return out

    def sinalizar(self, pid, forcar=False, inicio=None):
        """SIGTERM (Encerrar) ou SIGKILL (Forçar Encerrar). Confere o início para não matar um PID reciclado.
        Processo de outro usuário: pkexec kill. Devolve (ok, mensagem)."""
        if pid <= 1:
            return False, 'Esse processo não pode ser encerrado.'
        try:
            p = self.ps.Process(pid)
            if inicio is not None and abs(p.create_time() - inicio) > 0.05:
                return False, 'O processo já terminou.'
        except self.ps.NoSuchProcess:
            return False, 'O processo já terminou.'
        sig = signal.SIGKILL if forcar else signal.SIGTERM
        try:
            self._kill(pid, sig)
            return True, ''
        except ProcessLookupError:
            return False, 'O processo já terminou.'
        except PermissionError:
            pass
        if not shutil.which('pkexec'):
            return False, 'Sem permissão para encerrar o processo (pkexec não encontrado).'
        try:
            r = self._run(['pkexec', 'kill', '-KILL' if forcar else '-TERM', str(pid)],
                          capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            return False, str(e)
        if r.returncode == 0:
            return True, ''
        return False, 'Autorização negada ou cancelada.' if r.returncode in (126, 127) else (r.stderr or '').strip()


# ---------------------------------------------------------------- taxas entre amostras
class Amostrador:
    """Calcula % de CPU, despertares/s e as taxas do sistema a partir de duas leituras seguidas."""

    def __init__(self, coletor, relogio=time.monotonic, agora=time.time):
        self.c = coletor
        self.relogio = relogio
        self.agora = agora
        self.ant = {}              # pid → (t, cpu_tempo, ctx, início)
        self.ant_sis = None
        self.n_threads = 0
        self.n_proc = 0

    def processos(self, conexoes=False):
        t = self.relogio()
        brutos = self.c.processos()
        con = self.c.conexoes() if conexoes else None
        agora = self.agora()
        novo = {}
        threads = 0
        for pid, d in brutos.items():
            a = self.ant.get(pid)
            cpu = 0.0
            ctx = d.get('ctx')
            desp = 0.0 if ctx is not None else None        # None: a aba atual não lê os despertares
            if a and a[3] == d.get('inicio') and t > a[0]:
                dt = t - a[0]
                cpu = max(0.0, d['cpu_tempo'] - a[1]) / dt * 100
                if ctx is not None and a[2] is not None:
                    desp = max(0, ctx - a[2]) / dt
            d['cpu'] = cpu
            d['tempo'] = d['cpu_tempo']
            d['desp'] = desp
            d['impacto'] = impacto_energetico(cpu, desp or 0)
            idade = max(1.0, min(agora - (d.get('inicio') or agora), 12 * 3600))
            d['media'] = round(min(d['cpu_tempo'], idade) / idade * 100 * 0.9, 1)
            d['appnap'] = 'Não'
            d['conex'] = (con.get(pid, 0) if con is not None else None)
            threads += d.get('threads') or 0
            novo[pid] = (t, d['cpu_tempo'], ctx, d.get('inicio'))
        self.ant = novo
        self.n_threads = threads
        self.n_proc = len(brutos)
        return brutos

    def sistema(self):
        t = self.relogio()
        s = self.c.sistema()
        a, self.ant_sis = self.ant_sis, (t, s)
        r = {'mem': s['mem'], 'disco_total': s['disco'], 'rede_total': s['rede'],
             'n_proc': s.get('n_total') or self.n_proc, 'n_threads': self.n_threads}
        cpu = s['cpu']
        if a:
            dt = max(1e-6, t - a[0])
            ca = a[1]['cpu']
            dif = {k: max(0.0, cpu[k] - ca[k]) for k in cpu}
            tot = sum(dif.values()) or 1
            r['cpu'] = {k: dif[k] / tot * 100 for k in dif}
            r['disco'] = tuple(max(0, x - y) / dt for x, y in zip(s['disco'], a[1]['disco']))
            r['rede'] = tuple(max(0, x - y) / dt for x, y in zip(s['rede'], a[1]['rede']))
            swap_s = max(0, s['mem'].get('swap_es', 0) - a[1]['mem'].get('swap_es', 0)) / dt
        else:
            r['cpu'] = {'usuario': 0.0, 'sistema': 0.0, 'ocioso': 100.0}
            r['disco'] = (0.0,) * 4
            r['rede'] = (0.0,) * 4
            swap_s = 0
        m = s['mem']
        pct = m['usada'] / m['total'] * 100 if m['total'] else 0
        r['pressao'] = (pct, nivel_pressao(pct, swap_s))
        return r


# ---------------------------------------------------------------- modelo da tabela
class No:
    __slots__ = ('pid',)

    def __init__(self, pid):
        self.pid = pid


class ModeloProcessos(QAbstractItemModel):
    """Filtra e ordena sozinho (sem QSortFilterProxyModel, que chamaria o Python milhares de vezes por ciclo).
    Modo plano: processo que entra ou sai vira insert/remove de linhas, a nova ordem é um layoutChanged
    (a seleção acompanha) e os valores, um dataChanged. Árvore: reset só quando a estrutura muda."""
    estrutura_refeita = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.colunas = ABAS[0][1]
        self.dados = {}
        self.nos = {}
        self.arvore = False
        self.filhos = {RAIZ: []}
        self.pai = {}
        self.pos = {}
        self.chave = 'cpu'
        self.desc = True
        self.filtro = 'todos'
        self.busca = ''
        self.janelas = set()
        self.uid = os.getuid()

    # --- filtro e ordem
    def _visiveis(self, procs):
        ok = {p for p, d in procs.items() if aceita(d, self.filtro, self.busca, self.uid, self.janelas)}
        if self.arvore and len(ok) < len(procs):           # na árvore, os pais dos achados aparecem também
            for p in list(ok):
                pp = procs[p].get('ppid')
                while pp in procs and pp not in ok:
                    ok.add(pp)
                    pp = procs[pp].get('ppid')
        return ok

    def _ordenar(self, lst):
        k = self.chave
        numerica = COLUNAS[k][1]
        dd = self.dados

        def chave(p):
            v = dd[p].get(k)
            return ((-1 if v is None else v) if numerica else (v or '').lower(), p)
        return sorted(lst, key=chave, reverse=self.desc)

    def _estrutura(self, vis):
        filhos = {RAIZ: []}
        pai = {}
        for pid in vis:
            pp = self.dados[pid].get('ppid', 0)
            pp = pp if self.arvore and pp in vis and pp != pid else RAIZ
            pai[pid] = pp
            filhos.setdefault(pp, []).append(pid)
        return filhos, pai

    def _aplicar_estrutura(self, filhos, pai):
        self.filhos = {k: self._ordenar(v) for k, v in filhos.items()}
        self.pai = pai
        self.nos = {pid: self.nos.get(pid) or No(pid) for pid in pai}
        self.pos = {pid: i for lst in self.filhos.values() for i, pid in enumerate(lst)}

    def _reordenar(self):
        """layoutChanged só se a ordem mudou; os índices persistentes (seleção, abertos) seguem o PID."""
        novos = {k: self._ordenar(v) for k, v in self.filhos.items()}
        if novos == self.filhos:
            return
        self.layoutAboutToBeChanged.emit()
        velhos = self.persistentIndexList()
        self.filhos = novos
        self.pos = {pid: i for lst in novos.values() for i, pid in enumerate(lst)}
        self.changePersistentIndexList(velhos, [self.indice(i.internalPointer().pid, i.column()) for i in velhos])
        self.layoutChanged.emit()

    def _refazer(self, procs):
        self.beginResetModel()
        self.dados = procs
        self._aplicar_estrutura(*self._estrutura(self._visiveis(procs)))
        self.endResetModel()
        self.estrutura_refeita.emit()

    def atualizar(self, procs=None):
        """Devolve True se houve reset (só no modo árvore)."""
        procs = self.dados if procs is None else procs
        vis = self._visiveis(procs)
        if self.arvore:
            velhos = self.dados
            if vis != set(self.pai) or any(procs[p].get('ppid') != velhos[p].get('ppid') for p in vis):
                self._refazer(procs)
                return True
            self.dados = procs
            self._reordenar()
            ult = len(self.colunas) - 1
            for k, lst in self.filhos.items():
                if lst:
                    self.dataChanged.emit(self.createIndex(0, 0, self.nos[lst[0]]),
                                          self.createIndex(len(lst) - 1, ult, self.nos[lst[-1]]))
            return False
        lst = self.filhos[RAIZ]
        saem = set(lst) - vis
        if saem:
            for r in sorted((self.pos[p] for p in saem), reverse=True):
                self.beginRemoveRows(QModelIndex(), r, r)
                del lst[r]
                self.endRemoveRows()
            for p in saem:
                self.nos.pop(p, None)
                self.pai.pop(p, None)
            self.pos = {pid: i for i, pid in enumerate(lst)}
        self.dados = procs
        entram = sorted(vis - set(lst))
        if entram:
            n = len(lst)
            for p in entram:
                self.nos[p] = No(p)
                self.pai[p] = RAIZ
            self.beginInsertRows(QModelIndex(), n, n + len(entram) - 1)
            lst.extend(entram)
            for i, p in enumerate(entram):
                self.pos[p] = n + i
            self.endInsertRows()
        self._reordenar()
        lst = self.filhos[RAIZ]
        if lst:
            self.dataChanged.emit(self.createIndex(0, 0, self.nos[lst[0]]),
                                  self.createIndex(len(lst) - 1, len(self.colunas) - 1, self.nos[lst[-1]]))
        return False

    def definir_filtro(self, filtro=None, busca=None, janelas=None):
        mudou = False
        for nome, v in (('filtro', filtro), ('busca', busca), ('janelas', janelas)):
            if v is not None and getattr(self, nome) != v:
                setattr(self, nome, v)
                mudou = True
        if mudou and not (janelas is not None and filtro is None and busca is None and self.filtro != 'janelas'):
            self.atualizar()
        return mudou

    def definir_arvore(self, sim):
        if sim != self.arvore:
            self.arvore = sim
            self._refazer(self.dados)

    def definir_colunas(self, cols):
        self.beginResetModel()
        self.colunas = cols
        self.endResetModel()

    def sort(self, col, ordem=Qt.AscendingOrder):
        if 0 <= col < len(self.colunas):
            self.chave = self.colunas[col]
            self.desc = ordem == Qt.DescendingOrder
            self._reordenar()

    def indice(self, pid, col=0):
        if pid not in self.pos or pid not in self.nos:
            return QModelIndex()
        return self.createIndex(self.pos[pid], col, self.nos[pid])

    # --- interface do Qt
    def index(self, row, col, parent=QModelIndex()):
        lst = self.filhos.get(parent.internalPointer().pid if parent.isValid() else RAIZ)
        if not lst or row < 0 or row >= len(lst) or col < 0 or col >= len(self.colunas):
            return QModelIndex()
        return self.createIndex(row, col, self.nos[lst[row]])

    def parent(self, idx=None):
        if idx is None:
            return QAbstractItemModel.parent(self)
        if not idx.isValid():
            return QModelIndex()
        pp = self.pai.get(idx.internalPointer().pid, RAIZ)
        if pp == RAIZ or pp not in self.pos:
            return QModelIndex()
        return self.createIndex(self.pos[pp], 0, self.nos[pp])

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid():
            if parent.column() > 0 or not self.arvore:
                return 0
            return len(self.filhos.get(parent.internalPointer().pid, ()))
        return len(self.filhos[RAIZ])

    def columnCount(self, parent=QModelIndex()):
        return len(self.colunas)

    def pid_de(self, idx):
        return idx.internalPointer().pid if idx.isValid() else None

    def data(self, idx, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            d = self.dados.get(idx.internalPointer().pid)
            if d is None:
                return None
            k = self.colunas[idx.column()]
            return formatar(k, d.get(k))
        if role == Qt.TextAlignmentRole:
            return ALINHA[self.colunas[idx.column()]]
        if role == Qt.UserRole:
            d = self.dados.get(idx.internalPointer().pid)
            return valor_ordem(self.colunas[idx.column()], d) if d else None
        if role == Qt.ToolTipRole and idx.column() == 0:
            d = self.dados.get(idx.internalPointer().pid) or {}
            return d.get('cmd') or d.get('nome')
        return None

    def headerData(self, sec, ori, role=Qt.DisplayRole):
        if ori != Qt.Horizontal or sec >= len(self.colunas):
            return None
        k = self.colunas[sec]
        if role == Qt.DisplayRole:
            return COLUNAS[k][0]
        if role == Qt.TextAlignmentRole:
            return ALINHA[k]
        return None


class DelegadoLinha(QStyledItemDelegate):
    """Pinta as células à mão: linhas baixas como no Mac (o Kvantum deixaria ~32 px) e sem passar pelo
    estilo SVG do Kvantum a cada célula, que era o que mais gastava CPU no Mac a cada atualização."""
    ALTURA = 22

    def __init__(self, vista, modelo):
        super().__init__(vista)
        self.vista = vista
        self.modelo = modelo
        self.cores = cores()

    def sizeHint(self, op, idx):
        return QSize(60, self.ALTURA)

    def paint(self, p, op, idx):
        r = op.rect
        sel = op.state & QStyle.State_Selected
        if sel:
            p.fillRect(r, AZUL)
        elif ((r.top() + self.vista.verticalOffset()) // self.ALTURA) % 2:
            p.fillRect(r, self.cores['zebra'])
        texto = self.modelo.data(idx, Qt.DisplayRole)
        if not texto:
            return
        p.setPen(Qt.white if sel else self.cores['texto'])
        p.setFont(op.font)
        alvo = r.adjusted(6, 0, -6, 0)
        if idx.column() == 0:
            texto = op.fontMetrics.elidedText(texto, Qt.ElideRight, alvo.width())
        p.drawText(alvo, ALINHA[self.modelo.colunas[idx.column()]], texto)


ALINHA = {k: int((Qt.AlignRight if v[1] else Qt.AlignLeft) | Qt.AlignVCenter) for k, v in COLUNAS.items()}


# ---------------------------------------------------------------- desenho
def simbolo(nome, cor, tam=18):
    px = QPixmap(tam, tam)
    px.fill(Qt.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(tam / 24, tam / 24)
    p.setPen(QPen(cor, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    if nome == 'parar':
        p.drawEllipse(QRectF(3, 3, 18, 18))
        p.drawLine(QPointF(9, 9), QPointF(15, 15))
        p.drawLine(QPointF(15, 9), QPointF(9, 15))
    elif nome == 'info':
        p.drawEllipse(QRectF(3, 3, 18, 18))
        p.drawLine(QPointF(12, 11), QPointF(12, 17))
        p.setBrush(cor)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(12, 7.5), 1.3, 1.3)
    elif nome == 'mais':
        p.drawEllipse(QRectF(3, 3, 18, 18))
        p.setBrush(cor)
        p.setPen(Qt.NoPen)
        for x in (8, 12, 16):
            p.drawEllipse(QPointF(x, 12), 1.3, 1.3)
    elif nome == 'lupa':
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
    p.end()
    return px


class Faixa(QWidget):
    """Fundo pintado à mão (o Kvantum ignora fundos de folha de estilo). em_cima: linha no topo (painel)."""

    def __init__(self, em_cima=False):
        super().__init__()
        self.em_cima = em_cima

    def paintEvent(self, e):
        p = QPainter(self)
        c = cores()
        p.fillRect(self.rect(), c['painel'] if self.em_cima else c['barra'])
        p.setPen(QColor(0, 0, 0, 110) if tema_escuro() else QColor(0, 0, 0, 40))
        y = 0 if self.em_cima else self.height() - 1
        p.drawLine(0, y, self.width(), y)


class Botao(QWidget):
    clicado = pyqtSignal()

    def __init__(self, nome, dica=''):
        super().__init__()
        self.nome = nome
        self.setFixedSize(32, 28)
        self.setToolTip(dica)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, e):
        p = QPainter(self)
        if not self.isEnabled():
            p.setOpacity(0.35)
        p.drawPixmap(7, 5, simbolo(self.nome, cores()['texto'] if tema_escuro() else QColor(60, 60, 66), 18))

    def mouseReleaseEvent(self, e):
        if self.rect().contains(e.pos()) and self.isEnabled():
            self.clicado.emit()


class Segmentos(QWidget):
    """Controle segmentado (CPU | Memória | …) desenhado à mão."""
    mudou = pyqtSignal(int)

    def __init__(self, nomes):
        super().__init__()
        self.nomes = nomes
        self.atual = 0
        f = QFont(self.font())
        f.setPixelSize(12)
        self.setFont(f)
        fm = QFontMetrics(f)
        self.larguras = [fm.horizontalAdvance(n) + 26 for n in nomes]
        self.setFixedSize(sum(self.larguras) + 4, 26)
        self.setCursor(Qt.PointingHandCursor)

    def retangulo(self, i):
        x = 2 + sum(self.larguras[:i])
        return QRectF(x, 2, self.larguras[i], self.height() - 4)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = cores()
        cam = QPainterPath()
        cam.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 7, 7)
        p.fillPath(cam, c['seg'])
        for i, n in enumerate(self.nomes):
            r = self.retangulo(i)
            if i == self.atual:
                s = QPainterPath()
                s.addRoundedRect(r, 6, 6)
                if not tema_escuro():
                    p.fillPath(s.translated(0, 0.6), QColor(0, 0, 0, 30))
                p.fillPath(s, c['seg_on'])
            elif i != self.atual - 1 and i < len(self.nomes) - 1 and i + 1 != self.atual:
                p.setPen(c['linha'])
                p.drawLine(QPointF(r.right(), r.top() + 5), QPointF(r.right(), r.bottom() - 5))
            p.setPen(c['texto'])
            f = QFont(self.font())
            f.setWeight(QFont.DemiBold if i == self.atual else QFont.Normal)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, n)

    def mousePressEvent(self, e):
        for i in range(len(self.nomes)):
            if self.retangulo(i).contains(QPointF(e.pos())):
                self.escolher(i)
                return

    def escolher(self, i):
        if i != self.atual:
            self.atual = i
            self.update()
            self.mudou.emit(i)


class Grafico(QWidget):
    """Histórico desenhado. Modos: cpu (sistema vermelho + usuário azul, empilhados), pressao
    (barras verde/amarela/vermelha), espelhado (a para cima em azul, b para baixo em vermelho), linha."""

    def __init__(self, modo, n=90):
        super().__init__()
        self.modo = modo
        self.hist = deque(maxlen=n)
        self.setMinimumSize(200, 80)

    def adicionar(self, v):
        self.hist.append(v)
        if self.isVisible():
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = cores()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        cam = QPainterPath()
        cam.addRoundedRect(r, 5, 5)
        p.fillPath(cam, c['graf'])
        p.setPen(c['linha'])
        p.drawPath(cam)
        p.setClipPath(cam)
        n = self.hist.maxlen
        w, h = r.width(), r.height()
        passo = w / max(1, n - 1)
        x0 = r.right() - (len(self.hist) - 1) * passo
        pts = list(self.hist)
        if not pts:
            return
        if self.modo == 'cpu':
            def caminho(f):
                c2 = QPainterPath()
                c2.moveTo(x0, r.bottom())
                for i, v in enumerate(pts):
                    c2.lineTo(x0 + i * passo, r.bottom() - min(100, f(v)) / 100 * h)
                c2.lineTo(x0 + (len(pts) - 1) * passo, r.bottom())
                return c2
            total = caminho(lambda v: v[0] + v[1])
            sis = caminho(lambda v: v[0])
            p.fillPath(total, QColor(AZUL.red(), AZUL.green(), AZUL.blue(), 90))
            p.fillPath(sis, QColor(VERMELHO.red(), VERMELHO.green(), VERMELHO.blue(), 110))
            for cam2, cor in ((total, AZUL), (sis, VERMELHO)):
                p.strokePath(cam2, QPen(cor, 1.3))
        elif self.modo == 'pressao':
            cor_n = (VERDE, AMARELO, VERMELHO)
            for i, (pct, nivel) in enumerate(pts):
                x = x0 + i * passo
                alt = max(1.0, min(100, pct) / 100 * h)
                p.fillRect(QRectF(x - passo / 2, r.bottom() - alt, passo + 0.6, alt), cor_n[nivel])
        elif self.modo == 'espelhado':
            meio = r.top() + h / 2
            topo = max([max(a, b) for a, b in pts] + [1])
            for k, cor, sinal in ((0, AZUL, -1), (1, VERMELHO, 1)):
                c2 = QPainterPath()
                c2.moveTo(x0, meio)
                for i, v in enumerate(pts):
                    c2.lineTo(x0 + i * passo, meio + sinal * v[k] / topo * (h / 2 - 3))
                c2.lineTo(x0 + (len(pts) - 1) * passo, meio)
                p.fillPath(c2, QColor(cor.red(), cor.green(), cor.blue(), 110))
                p.strokePath(c2, QPen(cor, 1.2))
            p.setPen(c['linha'])
            p.drawLine(QPointF(r.left(), meio), QPointF(r.right(), meio))
        else:
            topo = max(pts + [10])
            c2 = QPainterPath()
            c2.moveTo(x0, r.bottom())
            for i, v in enumerate(pts):
                c2.lineTo(x0 + i * passo, r.bottom() - v / topo * (h - 4))
            c2.lineTo(x0 + (len(pts) - 1) * passo, r.bottom())
            p.fillPath(c2, QColor(VERDE.red(), VERDE.green(), VERDE.blue(), 110))
            p.strokePath(c2, QPen(VERDE, 1.3))


class Painel(Faixa):
    """Painel de baixo: colunas de rótulo/valor à esquerda e à direita, gráfico com título no meio."""

    def __init__(self, esquerda, titulo, grafico, direita):
        super().__init__(em_cima=True)
        self.setFixedHeight(150)
        self.valores = {}
        self.cores_val = {}
        self.rotulos = []
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 12, 18, 12)
        h.setSpacing(22)
        h.addLayout(self._coluna(esquerda), 0)
        meio = QVBoxLayout()
        meio.setSpacing(4)
        self.titulo = QLabel(titulo)
        self.titulo.setAlignment(Qt.AlignCenter)
        self.rotulos.append(self.titulo)
        meio.addWidget(self.titulo)
        self.grafico = grafico
        meio.addWidget(grafico, 1)
        h.addLayout(meio, 1)
        h.addLayout(self._coluna(direita), 0)

    def _coluna(self, itens):
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(3)
        for i, (chave, rotulo, cor) in enumerate(itens):
            a = QLabel(rotulo)
            b = QLabel('—')
            b.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            b.setMinimumWidth(78)
            self.rotulos.append(a)
            self.valores[chave] = b
            self.cores_val[chave] = cor
            g.addWidget(a, i, 0)
            g.addWidget(b, i, 1)
        g.setRowStretch(len(itens), 1)
        return g

    def estilo(self):
        c = cores()
        for a in self.rotulos:
            a.setStyleSheet(f'color: {css(c["sub"] if a is self.titulo else c["texto"])}; font-size: '
                            f'{"10px; font-weight: 600" if a is self.titulo else "12px"};')
        for k, b in self.valores.items():
            cor = self.cores_val.get(k) or c['texto']
            b.setStyleSheet(f'color: {css(cor)}; font-size: 12px; font-weight: 600;')
        self.update()

    def definir(self, valores):
        for k, v in valores.items():
            lab = self.valores.get(k)
            if lab is not None and lab.text() != v:
                lab.setText(v)


# ---------------------------------------------------------------- inspetor
class Inspetor(QDialog):
    encerrar = pyqtSignal(int)

    def __init__(self, pai, d):
        super().__init__(pai)
        self.pid = d['pid']
        self.setWindowTitle(f'{d.get("nome", "")} ({d["pid"]})')
        self.resize(720, 540)
        v = QVBoxLayout(self)
        topo = QFormLayout()
        topo.setLabelAlignment(Qt.AlignRight)

        def nd(x, f=str):
            return 'Acesso negado' if x is None else f(x)
        inicio = d.get('inicio')
        self.campos = {}
        for k, rot, val in (
                ('pai', 'Processo pai:', f'{d.get("nome_pai") or "—"} ({d.get("ppid")})'),
                ('usuario', 'Usuário:', d.get('usuario', '—')),
                ('grupo', 'Grupo:', d.get('grupo', '—')),
                ('cpu', '% CPU:', fmt_num(d.get('cpu'))),
                ('mem', 'Memória:', fmt_bytes((d.get('mem') or {}).get('real'))),
                ('threads', 'Threads:', str(d.get('threads', '—'))),
                ('tempo', 'Tempo de CPU:', fmt_tempo(d.get('cpu_tempo')))):
            lab = QLabel(val)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.campos[k] = lab
            topo.addRow(rot, lab)
        v.addLayout(topo)
        self.abas = QTabWidget()
        mem = d.get('mem') or {}
        full = d.get('mem_full') or {}
        linhas_mem = [('Memória Real', fmt_bytes(mem.get('real'))), ('Memória Virtual', fmt_bytes(mem.get('virtual'))),
                      ('Memória Compartilhada', fmt_bytes(mem.get('compart'))),
                      ('Memória Privada', fmt_bytes(full.get('uss')) if full else 'Acesso negado'),
                      ('Swap', fmt_bytes(full.get('swap')) if full else 'Acesso negado')]
        ctx = d.get('ctx') or (None, None)
        io = d.get('io') or {}
        linhas_est = [('Estado', nd(d.get('estado'))), ('Prioridade (nice)', nd(d.get('nice'))),
                      ('Iniciado em', time.strftime('%d/%m/%Y %H:%M:%S', time.localtime(inicio)) if inicio else '—'),
                      ('Trocas de contexto', f'{fmt_milhar(ctx[0])} voluntárias, {fmt_milhar(ctx[1])} involuntárias'),
                      ('Descritores abertos', nd(d.get('fds'))),
                      ('Bytes lidos', fmt_bytes(io.get('read_bytes')) if io else 'Acesso negado'),
                      ('Bytes gravados', fmt_bytes(io.get('write_bytes')) if io else 'Acesso negado'),
                      ('Executável', nd(d.get('exe'))), ('Diretório', nd(d.get('cwd')))]
        self.abas.addTab(self._form(linhas_mem), 'Memória')
        self.abas.addTab(self._form(linhas_est), 'Estatísticas')
        arq = d.get('arquivos')
        con = d.get('conexoes')
        texto = 'Acesso negado.' if arq is None else ('\n'.join(arq) or 'Nenhum arquivo comum aberto.')
        texto += '\n\nPortas e conexões:\n' + ('Acesso negado.' if con is None else ('\n'.join(con) or 'Nenhuma.'))
        self.abas.addTab(self._texto(texto), 'Arquivos e Portas Abertos')
        cmd = d.get('cmdline')
        self.abas.addTab(self._texto('Acesso negado.' if cmd is None else ' '.join(cmd) or '(vazia)'),
                         'Linha de Comando')
        amb = d.get('ambiente')
        self.abas.addTab(self._texto('Acesso negado.' if amb is None else
                                     '\n'.join(f'{k}={v}' for k, v in sorted(amb.items()))), 'Ambiente')
        v.addWidget(self.abas, 1)
        bt = QHBoxLayout()
        bt.addStretch(1)
        b = QPushButton('Encerrar…')
        b.clicked.connect(lambda: self.encerrar.emit(self.pid))
        bt.addWidget(b)
        f = QPushButton('Fechar')
        f.setDefault(True)
        f.clicked.connect(self.close)
        bt.addWidget(f)
        v.addLayout(bt)

    def _form(self, linhas):
        w = QWidget()
        fl = QFormLayout(w)
        fl.setLabelAlignment(Qt.AlignRight)
        for rot, val in linhas:
            lab = QLabel(val)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lab.setWordWrap(True)
            fl.addRow(rot + ':', lab)
        return w

    def _texto(self, t):
        e = QPlainTextEdit(t)
        e.setReadOnly(True)
        e.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        return e

    def atualizar(self, d):
        """Valores vivos vindos da tabela (sem reler /proc a cada ciclo)."""
        if not d:
            self.campos['cpu'].setText('o processo terminou')
            return
        self.campos['cpu'].setText(fmt_num(d.get('cpu')))
        self.campos['mem'].setText(fmt_bytes(d.get('mem')))
        self.campos['threads'].setText(str(d.get('threads')))
        self.campos['tempo'].setText(fmt_tempo(d.get('cpu_tempo')))


# ---------------------------------------------------------------- janela
class MonitorAtividade(QMainWindow):
    def __init__(self, coletor=None):
        super().__init__()
        self.coletor = coletor if coletor is not None else Coletor()
        self.amostrador = Amostrador(self.coletor)
        self.cfg_caminho = os.path.join(pasta_config(), 'macbook-monitor.json')
        self.cfg = {'aba': 0, 'filtro': 'todos', 'intervalo': 2}
        try:
            with open(self.cfg_caminho) as f:
                self.cfg.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.ordem = {i: (ABAS[i][1].index(ABAS[i][2]), Qt.DescendingOrder) for i in range(len(ABAS))}
        self.aba = int(self.cfg['aba']) if 0 <= int(self.cfg.get('aba', 0)) < len(ABAS) else 0
        self.filtro = self.cfg['filtro'] if self.cfg['filtro'] in NOME_FILTRO else 'todos'
        self.recolhidos = set()
        self.inspetores = []
        self.ultimo_sis = None
        self.resize(1000, 680)
        self.setMinimumSize(720, 480)
        self._montar()
        self._menus()
        self._estilo()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.atualizar)
        self.definir_intervalo(int(self.cfg.get('intervalo', 2)), gravar=False)
        self.segmentos.escolher(self.aba) if self.aba else self.trocar_aba(0)
        self.definir_filtro(self.filtro, gravar=False)
        self.atualizar()

    # ---------- montagem
    def _montar(self):
        central = QWidget()
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        barra = Faixa()
        barra.setFixedHeight(52)
        h = QHBoxLayout(barra)
        h.setContentsMargins(14, 6, 12, 6)
        h.setSpacing(4)
        tit = QVBoxLayout()
        tit.setSpacing(0)
        self.t_nome = QLabel('Monitor de Atividade')
        self.t_sub = QLabel()
        tit.addStretch(1)
        tit.addWidget(self.t_nome)
        tit.addWidget(self.t_sub)
        tit.addStretch(1)
        h.addLayout(tit)
        h.addSpacing(14)
        self.b_parar = Botao('parar', 'Encerrar processo')
        self.b_parar.clicado.connect(lambda: self.encerrar_escolhido(False))
        self.b_info = Botao('info', 'Inspecionar processo (⌘I)')
        self.b_info.clicado.connect(self.inspecionar)
        self.b_mais = Botao('mais', 'Visualizar')
        self.b_mais.clicado.connect(lambda: self.menu_filtro.exec_(self.b_mais.mapToGlobal(
            self.b_mais.rect().bottomLeft())))
        for b in (self.b_parar, self.b_info, self.b_mais):
            h.addWidget(b)
        h.addStretch(1)
        self.segmentos = Segmentos([a[0] for a in ABAS])
        self.segmentos.mudou.connect(self.trocar_aba)
        h.addWidget(self.segmentos)
        h.addStretch(1)
        self.busca = QLineEdit()
        self.busca.setObjectName('busca')
        self.busca.setPlaceholderText('Buscar')
        self.busca.setClearButtonEnabled(True)
        self.busca.setFixedWidth(180)
        self.busca.addAction(QIcon(simbolo('lupa', QColor(140, 140, 146), 14)), QLineEdit.LeadingPosition)
        self.busca.textChanged.connect(lambda t: self.modelo.definir_filtro(busca=t))
        h.addWidget(self.busca)
        v.addWidget(barra)

        self.modelo = ModeloProcessos()
        self.proxy = self.modelo               # nome antigo, usado pelos testes
        self._estado = (None, 0)
        self._ultimo = 0.0
        self.tabela = QTreeView()
        self.tabela.setObjectName('tabela')
        self.tabela.setModel(self.modelo)
        self.modelo.modelAboutToBeReset.connect(self._guardar_estado)
        self.modelo.modelReset.connect(self._depois_do_reset)
        self.tabela.setUniformRowHeights(True)
        self.delegado = DelegadoLinha(self.tabela, self.modelo)
        self.tabela.setItemDelegate(self.delegado)
        self.tabela.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tabela.setRootIsDecorated(False)
        self.tabela.setSortingEnabled(True)
        self.tabela.setFrameShape(QFrame.NoFrame)
        self.tabela.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabela.setExpandsOnDoubleClick(False)
        self.tabela.setAllColumnsShowFocus(True)
        self.tabela.setIndentation(14)
        self.tabela.doubleClicked.connect(lambda _: self.inspecionar())
        self.tabela.collapsed.connect(lambda i: self.recolhidos.add(self.modelo.pid_de(i)))
        self.tabela.expanded.connect(lambda i: self.recolhidos.discard(self.modelo.pid_de(i)))
        cab = self.tabela.header()
        cab.setStretchLastSection(False)
        cab.setHighlightSections(False)
        cab.setSortIndicatorShown(True)
        cab.sortIndicatorChanged.connect(self._ordem_mudou)
        self.tabela.selectionModel().selectionChanged.connect(lambda *_: self._botoes())
        v.addWidget(self.tabela, 1)

        self.paineis = QStackedWidget()
        self.p_cpu = Painel([('sis', 'Sistema:', VERMELHO), ('usu', 'Usuário:', AZUL), ('oci', 'Ociosa:', None)],
                            'CARGA DA CPU', Grafico('cpu'), [('thr', 'Threads:', None), ('proc', 'Processos:', None)])
        self.p_mem = Painel([('fis', 'Memória Física:', None), ('usada', 'Memória Usada:', None),
                             ('cache', 'Arquivos em Cache:', None), ('swap', 'Swap Usado:', None)],
                            'PRESSÃO DE MEMÓRIA', Grafico('pressao'),
                            [('disp', 'Disponível:', None), ('pressao', 'Pressão:', None)])
        self.p_ene = Painel([('imp', 'Impacto Energético:', None), ('apps', 'Meus Processos:', None)],
                            'IMPACTO ENERGÉTICO', Grafico('linha'),
                            [('fonte', 'Fonte de Energia:', None), ('bat', 'Bateria:', None)])
        self.p_ene.definir({'fonte': 'Adaptador de energia (CA)', 'bat': 'Sem bateria'})
        self.p_dis = Painel([('leit', 'Leituras:', AZUL), ('grav', 'Gravações:', VERMELHO),
                             ('leit_s', 'Leituras/s:', AZUL), ('grav_s', 'Gravações/s:', VERMELHO)],
                            'DADOS', Grafico('espelhado'),
                            [('dl', 'Dados lidos:', AZUL), ('dg', 'Dados gravados:', VERMELHO),
                             ('dl_s', 'Dados lidos/s:', AZUL), ('dg_s', 'Dados gravados/s:', VERMELHO)])
        self.p_rede = Painel([('prx', 'Pacotes recebidos:', AZUL), ('ptx', 'Pacotes enviados:', VERMELHO),
                              ('prx_s', 'Pacotes recebidos/s:', AZUL), ('ptx_s', 'Pacotes enviados/s:', VERMELHO)],
                             'DADOS', Grafico('espelhado'),
                             [('drx', 'Dados recebidos:', AZUL), ('dtx', 'Dados enviados:', VERMELHO),
                              ('drx_s', 'Dados recebidos/s:', AZUL), ('dtx_s', 'Dados enviados/s:', VERMELHO)])
        for p in (self.p_cpu, self.p_mem, self.p_ene, self.p_dis, self.p_rede):
            self.paineis.addWidget(p)
        self.paineis.setFixedHeight(150)
        v.addWidget(self.paineis)
        self.setCentralWidget(central)

    def _menus(self):
        def acao(menu, nome, atalho, f, grupo=None, dados=None):
            a = QAction(nome, self)
            if atalho:
                a.setShortcuts([QKeySequence(x) for x in (atalho if isinstance(atalho, (list, tuple)) else [atalho])])
            if grupo is not None:
                a.setCheckable(True)
                grupo.addAction(a)
                a.setData(dados)
            a.triggered.connect(f)
            menu.addAction(a)
            self.addAction(a)
            return a
        m = self.menuBar().addMenu('Arquivo')
        acao(m, 'Fechar', 'Ctrl+W', self.close)
        acao(m, 'Sair do Monitor de Atividade', 'Ctrl+Q', self.close)
        m = self.menuBar().addMenu('Editar')
        acao(m, 'Buscar', 'Ctrl+F', self.focar_busca)
        m = self.menuBar().addMenu('Visualizar')
        self.g_filtro = QActionGroup(self)
        self.a_filtro = {}
        for k, nome in FILTROS:
            self.a_filtro[k] = acao(m, nome, None, lambda _=0, k=k: self.definir_filtro(k), self.g_filtro, k)
        m.addSeparator()
        sub = m.addMenu('Frequência de Atualização')
        self.g_freq = QActionGroup(self)
        self.a_freq = {}
        for s, nome in ((1, 'Com Muita Frequência (1 s)'), (2, 'Com Frequência (2 s)'), (5, 'Normalmente (5 s)')):
            self.a_freq[s] = acao(sub, nome, None, lambda _=0, s=s: self.definir_intervalo(s), self.g_freq, s)
        m.addSeparator()
        acao(m, 'Inspecionar Processo', 'Ctrl+I', self.inspecionar)
        acao(m, 'Encerrar Processo', None, lambda: self.encerrar_escolhido(False))
        self.a_forcar = acao(m, 'Forçar Encerramento do Processo', 'Ctrl+Alt+Q', lambda: self.encerrar_escolhido(True))
        m.addSeparator()
        for i, (nome, _, _) in enumerate(ABAS):
            acao(m, nome, f'Ctrl+{i + 1}', lambda _=0, i=i: self.segmentos.escolher(i))
        self.menu_filtro = QMenu(self)
        for k, nome in FILTROS:
            self.menu_filtro.addAction(self.a_filtro[k])
        m = self.menuBar().addMenu('Janela')
        acao(m, 'Minimizar', 'Ctrl+M', self.showMinimized)

    def _estilo(self):
        _TEMA[1] = None                                   # o tema pode ter acabado de mudar
        c = cores()
        self.setStyleSheet(f"""
            QTreeView#tabela {{ background: {css(c['fundo'])}; alternate-background-color: {css(c['zebra'])};
                color: {css(c['texto'])}; selection-background-color: {css(AZUL)}; selection-color: white;
                font-size: 12px; outline: none; border: none; }}
            QTreeView#tabela::item {{ padding: 0 4px; border: none; }}
            QTreeView#tabela::item:selected {{ background: {css(AZUL)}; color: white; }}
            QHeaderView::section {{ background: {css(c['fundo'])}; color: {css(c['sub'])}; border: none;
                border-bottom: 1px solid {css(c['linha'])}; border-right: 1px solid {css(c['linha'])};
                padding: 4px 6px; padding-right: 14px; font-size: 11px; font-weight: 600; }}
            QLineEdit#busca {{ background: {css(c['seg'])}; border: none; border-radius: 7px; padding: 4px 6px;
                color: {css(c['texto'])}; font-size: 13px; }}
        """)
        self.delegado.cores = c
        self.t_nome.setStyleSheet(f'color: {css(c["texto"])}; font-weight: 700; font-size: 13px;')
        self.t_sub.setStyleSheet(f'color: {css(c["sub"])}; font-size: 11px;')
        for i in range(self.paineis.count()):
            self.paineis.widget(i).estilo()

    def changeEvent(self, e):
        if e.type() in (QEvent.PaletteChange, QEvent.ApplicationPaletteChange) and not getattr(self, '_estilando', 0):
            self._estilando = 1
            self._estilo()
            self._estilando = 0
        if e.type() == QEvent.WindowStateChange and not self.isMinimized():
            QTimer.singleShot(0, self.atualizar)           # volta do minimizado com dados frescos
        super().changeEvent(e)

    # ---------- configuração
    def _gravar(self):
        try:
            os.makedirs(os.path.dirname(self.cfg_caminho), exist_ok=True)
            with open(self.cfg_caminho, 'w') as f:
                json.dump({'aba': self.aba, 'filtro': self.filtro, 'intervalo': self.timer.interval() // 1000}, f)
        except OSError:
            pass

    def definir_intervalo(self, s, gravar=True):
        s = s if s in (1, 2, 5) else 2
        self.timer.start(s * 1000)
        self.a_freq[s].setChecked(True)
        if gravar:
            self._gravar()

    def definir_filtro(self, k, gravar=True):
        self.filtro = k
        self.a_filtro[k].setChecked(True)
        arvore = k == 'hierarquico'
        if arvore != self.modelo.arvore:
            self.tabela.setRootIsDecorated(arvore)
            self.modelo.definir_arvore(arvore)
        if k == 'janelas':
            self.modelo.janelas = self.coletor.janelas()
        self.modelo.definir_filtro(filtro=k)
        self.t_sub.setText(NOME_FILTRO[k])
        self.setWindowTitle(f'Monitor de Atividade ({NOME_FILTRO[k]})')
        if gravar:
            self._gravar()

    def trocar_aba(self, i):
        self.aba = i
        nome, cols, _ = ABAS[i]
        self.modelo.definir_colunas(cols)
        cab = self.tabela.header()
        cab.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in range(1, len(cols)):
            cab.setSectionResizeMode(c, QHeaderView.Interactive)
            cab.resizeSection(c, 150 if cols[c] in ('impacto', 'media', 'gravados', 'lidos', 'compart') else 100)
        col, ordem = self.ordem[i]
        self.tabela.sortByColumn(col, ordem)
        self.paineis.setCurrentIndex(i)
        if self.modelo.dados and time.monotonic() - self._ultimo > 0.6:   # intervalo curto = % de CPU ruidosa
            QTimer.singleShot(0, self.atualizar)          # cada aba lê arquivos diferentes do /proc
        self._gravar()

    def _ordem_mudou(self, col, ordem):
        self.ordem[self.aba] = (col, ordem)

    def _guardar_estado(self):
        self._estado = (self.pid_escolhido(), self.tabela.verticalScrollBar().value())

    def _depois_do_reset(self):
        """Reset do modelo (árvore que mudou, troca de aba): reabre a árvore, refaz a seleção e a rolagem."""
        pid, rolagem = self._estado
        if self.modelo.arvore:
            guardados = set(self.recolhidos)              # o expandAll pode emitir expanded e esvaziar o conjunto
            self.tabela.expandAll()
            self.recolhidos = guardados
            for p in list(guardados):
                i = self.modelo.indice(p)
                if i.isValid():
                    self.tabela.collapse(i)
                else:
                    self.recolhidos.discard(p)
        if pid is not None:
            i = self.modelo.indice(pid)
            if i.isValid():
                self.tabela.setCurrentIndex(i)
        self.tabela.verticalScrollBar().setValue(rolagem)
        self._botoes()

    # ---------- seleção
    def pid_escolhido(self):
        sel = self.tabela.selectionModel().selectedRows()
        if not sel:
            return None
        return self.modelo.pid_de(sel[0])

    def escolher_pid(self, pid):
        i = self.modelo.indice(pid)
        if i.isValid():
            self.tabela.setCurrentIndex(i)
            self.tabela.scrollTo(i)
            return True
        return False

    def _botoes(self):
        tem = self.pid_escolhido() is not None
        self.b_parar.setEnabled(tem)
        self.b_info.setEnabled(tem)

    def focar_busca(self):
        self.busca.setFocus()
        self.busca.selectAll()

    # ---------- atualização
    def atualizar(self):
        self._ultimo = time.monotonic()
        oculto = self.isMinimized() or not self.isVisible()
        if not oculto or not self.modelo.dados:
            self.coletor.ler_io = self.aba == 3
            self.coletor.ler_ctx = self.aba in (0, 2)
            self.coletor.ler_compart = self.aba == 1
            procs = self.amostrador.processos(conexoes=self.aba == 4)
            if self.filtro == 'janelas':
                self.modelo.janelas = self.coletor.janelas()
            pid = self.pid_escolhido()
            self.modelo.atualizar(procs)
            if pid is not None and pid not in procs:     # o escolhido terminou: o Qt pularia para o vizinho
                self.tabela.selectionModel().clear()
                self._botoes()
            for d in list(self.inspetores):
                d.atualizar(procs.get(d.pid))
        s = self.amostrador.sistema()
        self.ultimo_sis = s
        self._paineis(s)

    def _paineis(self, s):
        cpu = s['cpu']
        self.p_cpu.grafico.adicionar((cpu['sistema'], cpu['usuario']))
        self.p_cpu.definir({'sis': fmt_num(cpu['sistema'], 2) + '%', 'usu': fmt_num(cpu['usuario'], 2) + '%',
                            'oci': fmt_num(cpu['ocioso'], 2) + '%', 'thr': fmt_milhar(s['n_threads']),
                            'proc': fmt_milhar(s['n_proc'])})
        m = s['mem']
        pct, nivel = s['pressao']
        self.p_mem.grafico.adicionar((pct, nivel))
        self.p_mem.definir({'fis': fmt_bytes(m['total']), 'usada': fmt_bytes(m['usada']),
                            'cache': fmt_bytes(m['cache']), 'swap': fmt_bytes(m['swap_usado']),
                            'disp': fmt_bytes(m['disponivel']),
                            'pressao': f'{fmt_num(pct, 0)}% · {("normal", "alta", "crítica")[nivel]}'})
        self.p_mem.cores_val['pressao'] = (VERDE, AMARELO, VERMELHO)[nivel]
        cor = (VERDE, AMARELO, VERMELHO)[nivel]
        self.p_mem.valores['pressao'].setStyleSheet(f'color: {css(cor)}; font-size: 12px; font-weight: 600;')
        dados = self.modelo.dados
        imp = sum(d.get('impacto') or 0 for d in dados.values())
        self.p_ene.grafico.adicionar(imp)
        self.p_ene.definir({'imp': fmt_num(imp),
                            'apps': str(sum(1 for d in dados.values() if d.get('uid') == self.modelo.uid))})
        dt, dr = s['disco_total'], s['disco']
        self.p_dis.grafico.adicionar((dr[2], dr[3]))
        self.p_dis.definir({'leit': fmt_milhar(dt[0]), 'grav': fmt_milhar(dt[1]), 'leit_s': fmt_num(dr[0], 0),
                            'grav_s': fmt_num(dr[1], 0), 'dl': fmt_bytes(dt[2]), 'dg': fmt_bytes(dt[3]),
                            'dl_s': fmt_bytes(dr[2]), 'dg_s': fmt_bytes(dr[3])})
        nt, nr = s['rede_total'], s['rede']
        self.p_rede.grafico.adicionar((nr[2], nr[3]))
        self.p_rede.definir({'prx': fmt_milhar(nt[0]), 'ptx': fmt_milhar(nt[1]), 'prx_s': fmt_num(nr[0], 0),
                             'ptx_s': fmt_num(nr[1], 0), 'drx': fmt_bytes(nt[2]), 'dtx': fmt_bytes(nt[3]),
                             'drx_s': fmt_bytes(nr[2]), 'dtx_s': fmt_bytes(nr[3])})

    # ---------- ações
    def _confirmar(self, d, forcar):
        """'encerrar', 'forcar' ou None. Os testes trocam este método."""
        cx = QMessageBox(self)
        cx.setIcon(QMessageBox.Warning)
        cx.setWindowTitle('Monitor de Atividade')
        cx.setText(f'Tem certeza de que deseja encerrar o processo “{d.get("nome")}”?')
        cx.setInformativeText(f'PID {d.get("pid")} · usuário {d.get("usuario")}. Forçar Encerrar pode fazer o '
                              'processo perder dados não salvos.')
        b_forcar = cx.addButton('Forçar Encerrar', QMessageBox.DestructiveRole)
        cx.addButton('Cancelar', QMessageBox.RejectRole)
        b_enc = cx.addButton('Encerrar', QMessageBox.AcceptRole)
        cx.setDefaultButton(b_forcar if forcar else b_enc)
        cx.exec_()
        return {id(b_forcar): 'forcar', id(b_enc): 'encerrar'}.get(id(cx.clickedButton()))

    def _avisar(self, texto):
        QMessageBox.warning(self, 'Monitor de Atividade', texto)

    def encerrar_escolhido(self, forcar=False):
        pid = self.pid_escolhido()
        if pid is not None:
            self.encerrar_pid(pid, forcar)

    def encerrar_pid(self, pid, forcar=False):
        d = self.modelo.dados.get(pid) or {'pid': pid, 'nome': str(pid), 'usuario': '?'}
        r = self._confirmar(d, forcar)
        if not r:
            return False
        ok, msg = self.coletor.sinalizar(pid, r == 'forcar', d.get('inicio'))
        if not ok and msg:
            self._avisar(f'Não foi possível encerrar “{d.get("nome")}”.\n{msg}')
        QTimer.singleShot(400, self.atualizar)
        return ok

    def inspecionar(self):
        pid = self.pid_escolhido()
        if pid is None:
            return None
        for d in self.inspetores:
            if d.pid == pid:
                d.raise_()
                d.activateWindow()
                return d
        try:
            det = self.coletor.detalhes(pid)
        except Exception as e:                       # o processo pode ter terminado no meio
            self._avisar(f'Não foi possível inspecionar o processo {pid}.\n{e}')
            return None
        viva = self.modelo.dados.get(pid) or {}
        det.setdefault('cpu', viva.get('cpu'))
        dlg = Inspetor(self, det)
        dlg.setAttribute(Qt.WA_DeleteOnClose)
        dlg.encerrar.connect(lambda p: self.encerrar_pid(p))
        dlg.destroyed.connect(lambda *_, dlg=dlg: self.inspetores.remove(dlg) if dlg in self.inspetores else None)
        dlg.finished.connect(lambda *_, dlg=dlg: self.inspetores.remove(dlg) if dlg in self.inspetores else None)
        self.inspetores.append(dlg)
        dlg.show()
        return dlg


def main():
    if '--version' in sys.argv:
        print(f'macbook-monitor {__version__}')
        return
    for k, v in (('XDG_CURRENT_DESKTOP', 'KDE'), ('KDE_FULL_SESSION', 'true'), ('KDE_SESSION_VERSION', '5')):
        os.environ.setdefault(k, v)
    from PyQt5.QtNetwork import QLocalServer, QLocalSocket
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    app = QApplication(sys.argv)
    __import__('importlib.util').util.find_spec('macmenu') and __import__('macmenu').instalar(app)  # menu de texto do Mac
    s = QLocalSocket()
    s.connectToServer(SERVIDOR)
    if s.waitForConnected(300):                     # já aberto: só traz a janela para a frente
        s.write(b'mostrar')
        s.flush()
        s.waitForBytesWritten(300)
        return
    app.setApplicationName('Monitor de Atividade')
    app.setDesktopFileName('macbook-monitor')
    app.setWindowIcon(QIcon.fromTheme('utilities-system-monitor'))
    j = MonitorAtividade()
    QLocalServer.removeServer(SERVIDOR)
    srv = QLocalServer()
    srv.listen(SERVIDOR)

    def frente():
        j.showNormal()
        j.raise_()
        j.activateWindow()
        if shutil.which('wmctrl'):
            subprocess.call(['wmctrl', '-ia', hex(int(j.winId()))], stderr=subprocess.DEVNULL)

    def nova():
        con = srv.nextPendingConnection()
        con.readyRead.connect(lambda: (con.readAll(), frente()))
    srv.newConnection.connect(nova)
    j.show()
    if shutil.which('wmctrl'):
        QTimer.singleShot(250, lambda: subprocess.call(['wmctrl', '-ia', hex(int(j.winId()))],
                                                       stderr=subprocess.DEVNULL))
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
