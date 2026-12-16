# -*- coding: utf-8 -*-
"""
update_normalized_pe_overrides.py
מרענן את normalized_pe_overrides.json אוטומטית (ללא התערבות ידנית) מתוך
"הטבלה המרכזת" שמייצר סקיל ניתוח הדוחות הכספיים (maya-financial-reports-scan) -
קובץ Excel מצטבר בתיקיית OneDrive "סקירות שבועיות\\ניתוח דוחות רבעון X YYYY",
בשם "טבלה_מרכזת_רבעון_X_YYYY.xlsx".

לוקח שני מכפילים מנוטרלים (ללא רכיבים חד-פעמיים) עבור חברות ת"א-125 בלבד:
  - "מכפיל 4 רבעונים מנוטרל" (12 חודשים אחרונים) -> שדה "pe"
  - "מכפיל רבעון אחרון מנוטרל משונת" (רבעון אחרון, משוערך לשנה) -> שדה "pe_last_q"
חברה נכללת אם יש לה ערך בלפחות אחד מהשניים. מתאים שם חברה ל-sec_id (לפי
sector_mapping.json / market_pe_base.json / index_tiers.json + מיפוי כינויים
ידני לשמות שלא תואמים אוטומטית), וכותב/דוחף את normalized_pe_overrides.json -
בדיוק כמו שעושה update_market_pe_snapshot.py ל-market_pe_base.json.

זיהוי העמודות בטבלה המרכזת נעשה לפי שם הכותרת בפועל (שורה 1), לא לפי מיקום
קבוע - כי הטבלה מצטברת ומתעדכנת ע"י סקיל אחר (maya-financial-reports-scan)
שמוסיף לה מדי פעם עמודות חדשות, מה שמזיז את שאר העמודות ימינה. אם כותרת לא
נמצאת (או נמצאת יותר מפעם אחת - אי-ודאות) הריצה נעצרת עם שגיאה ברורה, במקום
לקרוא נתון מעמודה שגויה בשקט.

חברה שלא ניתן להתאים אוטומטית (שם חדש/לא מוכר) מדולגת עם אזהרה בלוג -
לא עוצרת את הריצה. יש לעדכן את NAME_ALIASES/MAYA_ID_ALIASES בסקריפט הזה אם
מצטברות הרבה אזהרות כאלה (למשל לבקש מ-Claude לעדכן את הסקריפט).

*** מיועד להרצה מתוזמנת (Task Scheduler), לא ידנית - ראו install_ta125_tasks.ps1 ***

שימוש:
    python update_normalized_pe_overrides.py
"""

import csv
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys

_REPO_DIR = pathlib.Path(__file__).parent
DOWNLOADS_DIR = _REPO_DIR / "downloads"
LOG_PATH = _REPO_DIR / "update_normalized_pe_overrides_log.txt"
OUT_PATH = _REPO_DIR / "normalized_pe_overrides.json"
ONEDRIVE_REPORTS_ROOT = pathlib.Path(os.path.expanduser("~")) / "OneDrive" / "סקירות שבועיות"

SOURCE_SHEET_SKIP = {"הערות"}
TA125_LABEL = 'ת"א-125'

# שמות בטבלה המרכזת שלא תואמים אוטומטית לשם המקוצר הקיים ב-
# sector_mapping.json/market_pe_base.json/index_tiers.json - נבדקו ואושרו ידנית
# (כולל אימות שווי שוק מול הדוח, ראו היסטוריית השיחה מ-16.12.2026).
# יש להוסיף שורה כאן אם מצטברת אזהרת "לא הותאם" לאותה חברה שוב ושוב.
NAME_ALIASES = {
    "פתאל": "1143429",
    "אלקטרה מוצרי צריכה": "5010129",
    "איביאי בית השקעות": "175018",
    "הפניקס פיננסים": "767012",
    "רציו אנרגיות": "394015",
    "מנועי בית שמש": "1081561",
    'רבוע כחול נדל"ן': "1098565",
    "מיטב בית השקעות": "1081843",
    "ישראמקו": "232017",
    "דיסקונט": "691212",
    "ניו-מד אנרג'י": "475020",
    "הבינלאומי": "593038",
    "הבורסה לניירות ערך בתל-אביב": "1159029",
    "החברה לישראל": "576017",
    "או.פי.סי אנרגיה": "1141571",
}

# גיבוי לפי "מזהה מאיה" (עמודה V) - לשורות שבהן עמודת השם נפגמת בחילוץ
# האוטומטי מהדוח (למשל שם החברה מוצג כמספר מקרי). התגלה לראשונה ב-16.12.2026
# עבור כלל ביטוח (מזהה מאיה 1785194), שהגיע בטעות עם שם "65".
MAYA_ID_ALIASES = {
    "1785194": "224014",  # כלל ביטוח
}


def log(msg: str) -> None:
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {msg}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def find_latest_central_table():
    """מוצא את הטבלה המרכזת העדכנית ביותר, בכל תת-תיקיית רבעון."""
    if not ONEDRIVE_REPORTS_ROOT.exists():
        return None
    candidates = list(ONEDRIVE_REPORTS_ROOT.glob("ניתוח דוחות רבעון */טבלה_מרכזת_רבעון_*.xlsx"))
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def find_latest_csv():
    csvs = sorted(DOWNLOADS_DIR.glob("tase_securities_*.csv"))
    return csvs[-1] if csvs else None


def read_price_anchors(csv_path):
    """sec_id -> מחיר (אגורות), מקובץ הנתונים היומי האחרון - עוגן הגלגול
    העתידי של המכפיל המנוטרל (אותה שיטה כמו market_pe_base.json)."""
    COL_SEC_ID, COL_PRICE, COL_PRICE_FALLBACK = 2, 4, 9
    DATA_START = 3

    def to_float(s):
        try:
            s = s.strip().replace(",", "")
            return float(s) if s else None
        except Exception:  # noqa: BLE001
            return None

    out = {}
    with open(csv_path, encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    for row in rows[DATA_START:]:
        if len(row) <= max(COL_PRICE, COL_PRICE_FALLBACK):
            continue
        sid = row[COL_SEC_ID].strip()
        price = to_float(row[COL_PRICE]) or to_float(row[COL_PRICE_FALLBACK])
        if price is not None:
            out[sid] = price
    return out


def build_name_index():
    """שם (כפי שמופיע ב-sector_mapping.json / market_pe_base.json / index_tiers.json) -> sec_id יחיד."""
    index = {}
    for fname in ("sector_mapping.json", "market_pe_base.json", "index_tiers.json"):
        p = _REPO_DIR / fname
        if not p.exists():
            continue
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
        data.pop("_meta", None)
        for sid, v in data.items():
            nm = (v or {}).get("name")
            if nm:
                index.setdefault(nm.strip(), set()).add(sid)

    def norm(s):
        s = s.replace('"', "").replace("'", "").replace("״", "").replace("׳", "")
        return re.sub(r"\s+", " ", s).strip()

    norm_index = {}
    for nm, sids in index.items():
        norm_index.setdefault(norm(nm), set()).update(sids)
    return index, norm_index, norm


def resolve_columns(ws):
    """מזהה את מיקום העמודות הדרושות לפי כותרת שורה 1 בפועל (לא לפי מיקום
    קבוע) - עמיד בפני הוספת/הזזת עמודות בטבלה המרכזת ע"י הסקיל שמייצר
    אותה. זורק שגיאה ברורה אם כותרת לא נמצאה או נמצאה יותר מפעם אחת,
    במקום לקרוא נתון מעמודה שגויה בשקט."""
    headers = {}
    for c in range(1, ws.max_column + 1):
        v = ws.cell(row=1, column=c).value
        if v:
            headers[c - 1] = str(v).strip()  # 0-based

    def find(required, exclude=()):
        matches = [i for i, h in headers.items()
                   if all(s in h for s in required) and not any(s in h for s in exclude)]
        if len(matches) != 1:
            found = [headers[i] for i in matches]
            raise RuntimeError(
                f"לא ניתן לזהות עמודה חד-משמעית לפי {required!r} בטבלה המרכזת "
                f"(נמצאו {len(matches)} התאמות: {found}) - כנראה שינוי מבנה בטבלה. "
                "יש לעדכן את update_normalized_pe_overrides.py (resolve_columns)."
            )
        return matches[0]

    return {
        "name": find(["חברה"]),
        "index": find(["מדד"]),
        "pe_last_q_norm": find(["מכפיל", "רבעון אחרון", "מנוטרל"]),
        "pe_4q_norm": find(["מכפיל", "4 רבעונים", "מנוטרל"]),
        "maya_id": find(["מזהה מאיה"]),
    }


def read_central_table_rows(xlsx_path):
    import openpyxl

    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    sheet_name = next((s for s in wb.sheetnames if s not in SOURCE_SHEET_SKIP), wb.sheetnames[0])
    ws = wb[sheet_name]
    cols = resolve_columns(ws)
    rows = []
    for r in range(2, ws.max_row + 1):
        name = ws.cell(row=r, column=cols["name"] + 1).value
        if not name:
            continue
        idx = ws.cell(row=r, column=cols["index"] + 1).value
        pe_4q = ws.cell(row=r, column=cols["pe_4q_norm"] + 1).value
        pe_last_q = ws.cell(row=r, column=cols["pe_last_q_norm"] + 1).value
        maya_id = ws.cell(row=r, column=cols["maya_id"] + 1).value
        if idx == TA125_LABEL and (pe_4q is not None or pe_last_q is not None):
            rows.append((
                str(name).strip(), pe_4q, pe_last_q,
                str(maya_id).strip() if maya_id is not None else None, r,
            ))
    return rows


def resolve_sec_id(name, maya_id, name_index, norm_index, norm):
    if name in NAME_ALIASES:
        return NAME_ALIASES[name]
    if maya_id and maya_id in MAYA_ID_ALIASES:
        return MAYA_ID_ALIASES[maya_id]
    if name in name_index and len(name_index[name]) == 1:
        return next(iter(name_index[name]))
    n = norm(name)
    if n in norm_index and len(norm_index[n]) == 1:
        return next(iter(norm_index[n]))
    return None


def run_git(args, check: bool = False):
    result = subprocess.run(
        ["git"] + args, cwd=str(_REPO_DIR), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        log(f"git {' '.join(args)} -> שגיאה: {result.stderr.strip()}")
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} נכשל")
    return result


def main() -> int:
    log("=== מתחיל עדכון שבועי של מכפילים מנוטרלים (normalized_pe_overrides.json) ===")

    table_path = find_latest_central_table()
    if table_path is None:
        log(f"❌ לא נמצאה טבלה מרכזת תחת {ONEDRIVE_REPORTS_ROOT} - עוצר.")
        return 1
    log(f"משתמש בטבלה המרכזת: {table_path}")

    csv_path = find_latest_csv()
    if csv_path is None:
        log("❌ לא נמצא קובץ CSV בתיקיית downloads - יש להריץ קודם ריצה יומית רגילה. עוצר.")
        return 1
    log(f"עוגן מחירים מקובץ: {csv_path.name}")

    pull = run_git(["pull", "--ff-only"])
    if pull.returncode != 0:
        log("⚠️  git pull נכשל - ממשיך עם הקבצים המקומיים; ה-push בסוף עשוי לדרוש טיפול ידני.")

    rows = read_central_table_rows(table_path)
    log(f"נמצאו {len(rows)} שורות ת\"א-125 עם לפחות מכפיל מנוטרל אחד (4 רבעונים ו/או רבעון אחרון) בטבלה המרכזת.")

    name_index, norm_index, norm = build_name_index()
    price_anchors = read_price_anchors(csv_path)

    out = {
        "_meta": {
            "source": f'ניתוח דוחות כספיים (סקירת מאיה) - {table_path.name}, '
                      'עמודות "מכפיל 4 רבעונים מנוטרל" ו"מכפיל רבעון אחרון מנוטרל משונת"',
            "as_of_csv": csv_path.name,
            "generated": datetime.date.today().isoformat(),
            "note": "pe הוא המכפיל המנוטרל מהדוח (4 רבעונים אחרונים, ללא רכיבים חד-פעמיים), "
                    "pe_last_q הוא המכפיל המנוטרל לרבעון האחרון בלבד (משוערך לשנה) - לשניהם "
                    "ייתכן שלא יהיה ערך לכל חברה. price_base הוא מחיר המניה (אגורות) בזמן הריצה. "
                    "הדשבורד מגלגל קדימה בכל יום לפי שינוי המחיר: מכפיל_נוכחי = pe * (מחיר_נוכחי/price_base) "
                    "(ובאותו אופן ל-pe_last_q). גובר על market_pe_base.json לאותו sec_id. "
                    "מתעדכן אוטומטית כל יום שני 06:00 מהטבלה המרכזת העדכנית.",
        }
    }
    unresolved = []
    for name, pe_4q, pe_last_q, maya_id, row_num in rows:
        sid = resolve_sec_id(name, maya_id, name_index, norm_index, norm)
        if not sid:
            unresolved.append((row_num, name, maya_id))
            continue
        out[sid] = {
            "name": next((nm for nm, sids in name_index.items() if sid in sids), name),
            "pe": pe_4q,
            "pe_last_q": pe_last_q,
            "price_base": price_anchors.get(sid),
            "quarter": table_path.stem.replace("טבלה_מרכזת_", "").replace("_", " "),
        }

    if unresolved:
        log(f"⚠️  {len(unresolved)} שורות לא הותאמו לני\"ע (ייתכן שם חברה חדש/לא מוכר) - דולגו:")
        for row_num, name, maya_id in unresolved:
            log(f"    שורה {row_num}: שם='{name}' מזהה מאיה={maya_id}")
        log("    יש לעדכן את NAME_ALIASES/MAYA_ID_ALIASES בסקריפט אם זה חוזר על עצמו.")

    log(f"✅ {len(out) - 1} ני\"ע נכתבו ל-normalized_pe_overrides.json.")

    tmp = OUT_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    tmp.replace(OUT_PATH)

    run_git(["add", "normalized_pe_overrides.json"], check=True)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=str(_REPO_DIR))
    if diff.returncode == 0:
        log("אין שינוי ב-normalized_pe_overrides.json לעומת הגרסה הקודמת - לא נדרש commit.")
        log("=== הסתיים (ללא שינוי) ===")
        return 0

    commit_msg = f"Weekly refresh of normalized PE overrides ({datetime.date.today().isoformat()})"
    run_git(["commit", "-m", commit_msg], check=True)

    push = run_git(["push"])
    if push.returncode != 0:
        log("⚠️  push נדחה - מנסה fetch+merge...")
        run_git(["fetch", "origin"], check=True)
        merge = run_git(["merge", "--no-edit", "origin/main"])
        if merge.returncode != 0:
            log("❌ merge נכשל - נדרש טיפול ידני (git status / git diff).")
            return 1
        push2 = run_git(["push"])
        if push2.returncode != 0:
            log("❌ push שני נכשל - נדרש טיפול ידני.")
            return 1

    log("✅ normalized_pe_overrides.json נדחף ל-GitHub בהצלחה.")
    log("=== הסתיים בהצלחה ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
