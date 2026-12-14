"""支持 ``python -m pinlens``。"""

from .cli.main import main

if __name__ == "__main__":
    raise SystemExit(main())
