"""Start DarLink:  python run.py          (creates sample data on first run)
   Start again from clean sample data:  python run.py --reset
"""
import shutil
import sys
from pathlib import Path

from darlink import create_app, database
from darlink.seed import DEMO_PASSWORD, USERS, seed

INSTANCE = Path(__file__).resolve().parent / "instance"

if __name__ == "__main__":
    if "--reset" in sys.argv and INSTANCE.exists():
        shutil.rmtree(INSTANCE)
    app = create_app()
    con = database.connect(app.config["DATABASE"])
    is_empty = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    con.close()
    if is_empty:
        seed(app.config["DATABASE"], app.config["UPLOADS"])
    print("\nDarLink is running at http://127.0.0.1:5000")
    print(f"Demo accounts (password {DEMO_PASSWORD}):")
    for role, _name, email, *_ in USERS[:4]:
        print(f"  {role:<9} {email}")
    print("Press Ctrl+C to stop.\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
