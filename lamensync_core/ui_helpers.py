import os
import sys
import shutil
import select

from lamensync_core.updater import get_current_version

class Colors:
    HEADER = '\033[95m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    WARNING = '\033[93m'
    FAIL = '\033[91m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'
    UNDERLINE = '\033[4m'

def color_supported():
    return sys.stdout.isatty() and os.environ.get('TERM') != 'dumb'

def color_print(text, color=None):
    if color_supported() and color is not None:
        print(f"{color}{text}{Colors.ENDC}")
    else:
        print(text)

def get_term_cols():
    try:
        return shutil.get_terminal_size(fallback=(80, 24)).columns
    except Exception:
        return 80

def center_text(text, width=None):
    if width is None:
        width = get_term_cols()
    if len(text) >= width:
        return text
    padding = (width - len(text)) // 2
    return ' ' * padding + text

def print_header():
    cols = get_term_cols()

    art = [
        "██╗      █████╗ ███╗   ███╗███████╗███╗   ██╗███████╗██╗   ██╗███╗   ██╗ ██████╗",
        "██║     ██╔══██╗████╗ ████║██╔════╝████╗  ██║██╔════╝╚██╗ ██╔╝████╗  ██║██╔════╝",
        "██║     ███████║██╔████╔██║█████╗  ██╔██╗ ██║███████╗ ╚████╔╝ ██╔██╗ ██║██║     ",
        "██║     ██╔══██║██║╚██╔╝██║██╔══╝  ██║╚██╗██║╚════██║  ╚██╔╝  ██║╚██╗██║██║     ",
        "███████╗██║  ██║██║ ╚═╝ ██║███████╗██║ ╚████║███████║   ██║   ██║ ╚████║╚██████╗",
        "╚══════╝╚═╝  ╚═╝╚═╝     ╚═╝╚══════╝╚═╝  ╚═══╝╚══════╝   ╚═╝   ╚═╝  ╚═══╝ ╚═════╝",
    ]
    subtitle = "Rapido. Fiel. Instantaneo."
    version = get_current_version()
    art_width = 80  # largura exata da arte ASCII

    # Padding esquerdo para centralizar o bloco de 80 colunas no terminal
    left_pad = max(0, (cols - art_width) // 2)

    if color_supported():
        orange = '\033[38;5;208m'
        reset = Colors.ENDC
        for line in art:
            print(' ' * left_pad + f"{orange}{line}{reset}")
        bar = "─" * art_width
        print(' ' * left_pad + f"{orange}{bar}{reset}")
        # Subtítulo e versão centralizados dentro do bloco de art_width
        print(' ' * left_pad + f"{subtitle:^{art_width}}")
        print(' ' * left_pad + f"{version:^{art_width}}")
    else:
        for line in art:
            print(' ' * left_pad + line)
        bar = "─" * art_width
        print(' ' * left_pad + bar)
        print(' ' * left_pad + f"{subtitle:^{art_width}}")
        print(' ' * left_pad + f"{version:^{art_width}}")
    print()


def print_info():
    color_print("\nTudo pronto.", Colors.GREEN)
    color_print("Use apenas em canais dos quais voce e proprietario ou tem autorizacao.", Colors.WARNING)
    print("Pressione Ctrl+C a qualquer momento para interromper com seguranca.")
    print("O progresso e salvo automaticamente e pode ser retomado depois.\n")


def timed_input(prompt, timeout=120, default=None):
    if not sys.stdin.isatty():
        if default is not None:
            print(f"{prompt}[STDIN nao interativo, usando padrao: {default}]")
        return default

    print(prompt, end='', flush=True)
    rlist, _, _ = select.select([sys.stdin], [], [], timeout)
    if rlist:
        return sys.stdin.readline().strip()
    print()
    if default is not None:
        print(f"[TIMEOUT] Nenhuma resposta em {timeout}s. Usando padrao: {default}")
    return default
