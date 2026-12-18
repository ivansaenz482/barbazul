"""Servidor local de desarrollo del Panel Maestro NovaSysT."""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    puerto = int(os.getenv("PORT", "5050"))
    print("=" * 60)
    print("NovaSysT Panel Maestro (desarrollo)")
    print(f"http://127.0.0.1:{puerto}")
    print("=" * 60)
    app.run(host="127.0.0.1", port=puerto, debug=True)
