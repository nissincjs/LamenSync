import os
import sys
import shutil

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
    version = "v1.0.0"

    if color_supported():
        orange = '\033[38;5;208m'
        reset = Colors.ENDC
        for line in art:
            print(center_text(f"{orange}{line}{reset}", cols))
        bar = "─" * 80
        print(center_text(f"{orange}{bar}{reset}", cols))
        print(center_text(subtitle, cols))
        print(center_text(version, cols))
    else:
        for line in art:
            print(center_text(line, cols))
        bar = "─" * 80
        print(center_text(bar, cols))
        print(center_text(subtitle, cols))
        print(center_text(version, cols))
    print()


def print_info():
    color_print("\nTudo pronto.", Colors.GREEN)
    color_print("Use apenas em canais dos quais voce e proprietario ou tem autorizacao.", Colors.WARNING)
    print("Pressione Ctrl+C a qualquer momento para interromper com seguranca.")
    print("O progresso e salvo automaticamente e pode ser retomado depois.\n")
