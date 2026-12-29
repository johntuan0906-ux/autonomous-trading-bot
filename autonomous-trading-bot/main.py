"""Chay thu vong quet don gian: python main.py [--once]. CHI chay thu (DRY_RUN=true)."""
import sys

from bot import TradingBot
from config import Settings


def main() -> None:
    cfg = Settings()
    if not cfg.dry_run:
        # (28/12, B-120) Duong cu nay mo lenh ma khong canh SL/TP, khong ADOPT, khong interlock LIVE.
        sys.exit("main.py chi de chay thu (DRY_RUN=true). Bot that: python run_forever.py")
    bot = TradingBot(cfg)
    if "--once" in sys.argv:
        print(bot.step())
    else:
        bot.run_forever()


if __name__ == "__main__":
    main()
