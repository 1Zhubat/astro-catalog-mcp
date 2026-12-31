"""从源码树运行，不要求安装项目包，也不切换当前工作区。"""
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from astro_catalog.cli import main
    raise SystemExit(main())
