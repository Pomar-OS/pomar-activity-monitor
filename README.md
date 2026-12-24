🇧🇷 Português · [🇺🇸 English](README.en.md)

# Pomar Monitor de Atividade

Processos e uso do computador nas abas CPU, Memória, Energia, Disco e Rede, com gráfico e inspetor.

Faz parte do **[Pomar OS](https://github.com/Pomar-OS/pomar-os)**, que dá o jeito do Mac a qualquer computador com Ubuntu 24.04, principalmente aos Macs antigos. O desenvolvimento acontece no `pomar-os`; este repositório é uma cópia sincronizada a cada versão, para quem quer estudar ou reaproveitar só este programa.

![Monitor de Atividade](https://raw.githubusercontent.com/Pomar-OS/pomar-os/main/docs/imagens/monitor-de-atividade.webp)

## O que faz

- Cada aba com as suas colunas e o painel de baixo com gráfico (Pressão de Memória colorida)
- Filtros: Todos, Hierarquicamente, Meus, do Sistema, Ativos e Janelas
- Inspetor (⌘I): memória, arquivos abertos, linha de comando e ambiente
- Encerrar e Forçar Encerrar (⌥⌘Q) com confirmação; confere o processo antes, para não errar de PID
- Leve: cerca de 3,6% de um núcleo aberto e 0,45% minimizado

## Atalhos

| Atalho | O que faz |
|---|---|
| ⌘I | inspetor |
| ⌥⌘Q | forçar encerrar |
| ⌘F | buscar |

## Usar

O jeito mais simples é instalar o Pomar OS inteiro: veja o [guia de instalação](https://github.com/Pomar-OS/pomar-os/blob/main/docs/INSTALAR.md).

Para estudar ou rodar só este programa num Ubuntu 24.04 com KDE Plasma 5, o código está em `src/` (com `src/comum/`, a biblioteca comum dos apps). As dependências de cada app estão na etapa `75-macos.sh` do pomar-os.

Os nomes que aparecem na tela vêm do pacote de marca (`src/comum/marca.py`).

## Testes

Os arquivos `teste_*.py` rodam sem tela (`QT_QPA_PLATFORM=offscreen`), com dados e serviços falsos.

## Licença e autores

GPL-3.0. Criado por **Alan Grossi** e **Claude** (Anthropic), 2026.

