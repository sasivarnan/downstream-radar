import sys

from downstream_radar.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["gate", *sys.argv[1:]]))
