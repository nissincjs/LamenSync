import os
import sys
import time
import logging
from datetime import datetime, timedelta

# Configuração de crash tracking
CRASH_WINDOW_SECONDS = 1800  # 30 minutos
MAX_CRASHES_IN_WINDOW = 10


def wait_with_backoff(attempt):
    """
    Calcula tempo de espera exponencial.
    attempt 1: 5s, 2: 10s, 3: 20s, 4: 40s, 5: 80s, 6+: 300s (5 min)
    """
    if attempt <= 0:
        attempt = 1
    return min(5 * (2 ** (attempt - 1)), 300)


def supervised_main(main_func):
    """
    Envolve a função main em um loop supervisor eterno.
    
    Se main_func lançar qualquer exceção (exceto KeyboardInterrupt e SystemExit),
    loga o erro, espera com backoff, e reinicia automaticamente.
    
    Args:
        main_func: Função callable a ser executada (geralmente main() de lamensync.py)
    """
    attempt = 0
    crash_times = []  # Timestamps de crashes recentes para detecção de loop

    while True:
        try:
            attempt += 1
            if attempt > 1:
                os.environ["LAMENSYNC_AUTO_RESUME"] = "1"
                # Limpa timestamps antigos
                now = datetime.now()
                cutoff = now - timedelta(seconds=CRASH_WINDOW_SECONDS)
                crash_times = [t for t in crash_times if t > cutoff]
                crash_times.append(now)

                if len(crash_times) >= MAX_CRASHES_IN_WINDOW:
                    logging.critical(
                        f"Muitos crashes ({len(crash_times)}) nos últimos "
                        f"{CRASH_WINDOW_SECONDS // 60} minutos. "
                        f"Aguardando 5 minutos antes de tentar novamente..."
                    )
                    time.sleep(300)
                    crash_times.clear()
                    attempt = 1
                    continue

            main_func()
            # main_func() retornou normalmente (fim da clonagem)
            # Não fazemos loop aqui — se chegou ao fim, foi sucesso
            break

        except KeyboardInterrupt:
            print("\nInterrompido pelo usuário.")
            raise SystemExit(0)

        except SystemExit as e:
            # SystemExit com code 0 = sucesso, != 0 = erro
            if e.code == 0:
                raise
            wait = wait_with_backoff(attempt)
            logging.error(f"SystemExit({e.code}). Reiniciando em {wait}s...")
            print(f"\n[SUPERVISOR] Erro crítico. Tentando novamente em {wait}s...")
            time.sleep(wait)

        except Exception as e:
            wait = wait_with_backoff(attempt)
            logging.error(
                f"Supervisor: crash detectado (tentativa {attempt}). "
                f"Erro: {e}. Reiniciando em {wait}s..."
            )
            print(f"\n[SUPERVISOR] Script caiu: {type(e).__name__}")
            print(f"[SUPERVISOR] Tentando novamente em {wait}s...")
            time.sleep(wait)