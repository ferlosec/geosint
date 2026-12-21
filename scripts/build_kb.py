"""Regenerate the bundled knowledge base in src/geosint/data/. Needs network and babel (dev extra)."""

from pathlib import Path

from geosint.kb import build

if __name__ == "__main__":
    dest = Path(__file__).resolve().parents[1] / "src" / "geosint" / "data"
    print(f"writing {dest}")
    build.write_all(dest)
