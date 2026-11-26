"""사전 수집 데이터 개수 확인 (preflight.ps1에서 호출). 출력: '<완료 작업 수> <성공 레코드 수>'"""
import sqlite3
from pathlib import Path

db = Path(__file__).resolve().parents[1] / "data" / "app.db"
if not db.exists():
    print("0 0")
else:
    connection = sqlite3.connect(db)
    jobs = connection.execute(
        "SELECT count(*) FROM collection_jobs WHERE source_type = 'prefetched' AND status = 'done'"
    ).fetchone()[0]
    items = connection.execute(
        "SELECT count(*) FROM items WHERE source_type = 'prefetched' AND status = 'ok'"
    ).fetchone()[0]
    connection.close()
    print(jobs, items)
