# Kailash Automobiles

Shop website for Kailash Automobiles, B H Road, Tiptur.

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8811
```

Open [http://127.0.0.1:8811/kailash/](http://127.0.0.1:8811/kailash/).

Staff login is at [http://127.0.0.1:8811/kailash/admin](http://127.0.0.1:8811/kailash/admin). Stock, invoices, part-request photos, and catalogue files stay in the local `data/` folder and are not stored in git.
