import flet as ft
import flet.canvas as cv
import datetime
import calendar
import hashlib
import hmac
import os

import firebase_admin
from firebase_admin import credentials, firestore
from google.cloud.firestore_v1.base_query import FieldFilter


# ==========================================
# Firebase 初期化（アプリ全体で1回だけ）
# ※main() の中に書くと、2人目がアクセスしたときに
# 　「もう初期化済み」エラーになるので外に書く
# ==========================================

# ★自分のPCの鍵の場所（test_firebase.py と同じパスにする）
KEY_PATH = r"C:\Users\zibat\Downloads\bandmatch2-f6a16-firebase-adminsdk-fbsvc-e2a688a715.json"

# Render では「Secret Files」に置いた鍵が /etc/secrets/ に入る
RENDER_KEY_PATH = "/etc/secrets/firebase-key.json"

if os.path.exists(KEY_PATH):
    # 自分のPCで動かすとき
    firebase_admin.initialize_app(credentials.Certificate(KEY_PATH))
elif os.path.exists(RENDER_KEY_PATH):
    # Render で動かすとき
    firebase_admin.initialize_app(credentials.Certificate(RENDER_KEY_PATH))
else:
    # Cloud Run で動かすとき（鍵なしで自動認証）
    firebase_admin.initialize_app()

db = firestore.client()


# ==========================================
# Firestore 用の小さな便利関数
# ==========================================

def eq(field, value):
    # where で使う「field == value」の条件
    return FieldFilter(field, "==", value)


def find(collection, field, value):
    # collection の中で field == value のドキュメントを全部取得
    return db.collection(collection).where(filter=eq(field, value)).get()


# ==========================================
# 学年コード ⇔ 表示名
# grade： 08=1年生 / 07=2年生 / 06=3年生(執行代) / 05=4年生
# ==========================================

GRADE_LABELS = {
    "08": "1年生",
    "07": "2年生",
    "06": "3年生",
    "05": "4年生",
}

# 学年ごとのパート割り振り優先度（執行代の06を最優先）
GRADE_WEIGHT = {
    "06": 4,
    "05": 3,
    "07": 2,
    "08": 1,
}

# ==========================================
# イベント関連の定数
# ==========================================

EVENT_TYPE_LABELS = {
    "teiki": "定期演奏会",
    "komaba": "駒場祭",
    "satsuki": "五月祭",
}

# 各イベントがどちらの合宿に対応するか
EVENT_TYPE_CAMP = {
    "teiki": "summer",
    "komaba": "summer",
    "satsuki": "spring",
}

CAMP_LABELS = {
    "spring": "春合宿",
    "summer": "夏合宿",
}

# ★新規：ホーム画面のデザイン用
CONTENT_WIDTH = 360

# ==========================================
# ★デザインの色（白ベース × 紺）。ここを変えると全体の色が変わる
# ==========================================
NAVY = "#1B2559"
SKY = "#5BA4CF"
RED = "#B23A32"
LINE = "#D9DEEA"       # 枠線
PALE = "#F3F5FA"       # 薄い背景

# ★背景のドットグリッド（ここを変えると濃さ・細かさが変わる）
DOT_COLOR = "#C8D1E4"
DOT_SIZE = 2      # ドットの直径
DOT_GAP = 10      # ドットの間隔

TEXT_MAIN = "#0B1026"  # ほぼ黒の紺
TEXT_SUB = "#3A4260"
TEXT_WARN = RED        # 未回答・未保存のお知らせ
TEXT_OK = "#1B6B3A"    # 登録済み・保存完了

# カレンダーの色（自分の出欠）。None は未回答
STATUS_COLORS = {
    None: "#FFFFFF",
    "出席": NAVY,
    "遅刻": "#F2B84B",
    "早退": SKY,
    "欠席": RED,
}

# 上の色の上にのせる文字の色
STATUS_TEXT_COLORS = {
    None: RED,
    "出席": "#FFFFFF",
    "遅刻": TEXT_MAIN,
    "早退": TEXT_MAIN,
    "欠席": "#FFFFFF",
}

# ★色だけに頼らず、文字でも出欠がわかるようにする
STATUS_MARKS = {
    None: "未",
    "出席": "出",
    "遅刻": "遅",
    "早退": "早",
    "欠席": "欠",
}

WEEKDAYS = "月火水木金土日"


def status_with_time(attendance):
    # ★例：「遅刻（19:00 到着予定）」。attendance は出欠のデータ（無ければ None）
    if not attendance:
        return "未回答"

    status = attendance.get("status", "")

    if status not in ("遅刻", "早退"):
        return status

    time = attendance.get("time")

    if not time:
        return f"{status}（時間未入力）"
    if time == "未定":
        return f"{status}（時間は未定）"
    if status == "遅刻":
        return f"{status}（{time} 到着予定）"
    return f"{status}（{time} に早退予定）"


def time_choices(start_time, end_time):
    # ★練習の開始〜終了の間を15分刻みで（両端は除く）
    def minutes(text):
        h, m = text.split(":")
        return int(h) * 60 + int(m)

    try:
        start, end = minutes(start_time), minutes(end_time)
    except ValueError:
        start, end = 7 * 60, 23 * 60

    first = (start // 15 + 1) * 15
    return [f"{t // 60:02d}:{t % 60:02d}" for t in range(first, end, 15)]


def default_categories(event_type):
    # 定期演奏会は「第1部/第2部/第3部/アンコール」
    # 駒場祭・五月祭は「通常(番号付き)/メイン/サブメイン/アンコール」
    if event_type == "teiki":
        return ["第1部", "第2部", "第3部", "アンコール"]
    else:
        return ["通常", "メイン", "サブメイン", "アンコール"]


# ==========================================
# ★新規：パスワードのハッシュ化
# パスワードをそのまま保存せず、元に戻せない形にして保存する
# ==========================================

def hash_password(password, salt=None):
    if salt is None:
        salt = os.urandom(16)
    hashed = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt, 200_000
    )
    return salt.hex() + ":" + hashed.hex()


def verify_password(password, stored):
    try:
        salt_hex, _ = stored.split(":")
        salt = bytes.fromhex(salt_hex)
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(hash_password(password, salt), stored)


# ==========================================
# 3つのイベントと分類を最初に1回だけ作成
# events のドキュメントIDはイベントの type（teiki など）
# ==========================================

def ensure_default_events():

    for ev_type, ev_name in EVENT_TYPE_LABELS.items():

        ev_ref = db.collection("events").document(ev_type)

        if not ev_ref.get().exists:
            ev_ref.set({"name": ev_name, "type": ev_type})

        parts = [p.to_dict() for p in find("event_parts", "event_id", ev_type)]

        existing_labels = [p["label"] for p in parts]
        max_order = max((p["sort_order"] for p in parts), default=-1)

        # まだ無いデフォルト分類があれば追加する
        for label in default_categories(ev_type):
            if label not in existing_labels:
                max_order += 1
                db.collection("event_parts").add(
                    {
                        "event_id": ev_type,
                        "label": label,
                        "sort_order": max_order,
                    }
                )


ensure_default_events()


# ==========================================
# ユーザー関連
# ==========================================

def display_name(user_data):
    return user_data.get("nickname") or user_data.get("email", "")


def get_user_name(user_id):
    doc = db.collection("users").document(user_id).get()
    if not doc.exists:
        return "（不明なユーザー）"
    return display_name(doc.to_dict())


def get_club_passcode():
    # ★新規：サークルの合言葉を取得（未設定なら空文字）
    doc = db.collection("settings").document("club").get()
    if not doc.exists:
        return ""
    return doc.to_dict().get("passcode", "")


DEFAULT_PRACTICE_LOCATIONS = ["2食", "駒場", "安田講堂"]


def get_practice_locations():
    # ★新規：練習場所の一覧（管理者が追加した場所も含む）
    doc = db.collection("settings").document("practice").get()
    if doc.exists and doc.to_dict().get("locations"):
        return list(doc.to_dict()["locations"])
    return list(DEFAULT_PRACTICE_LOCATIONS)


def years_dropdown(label, value):
    # ★楽器歴を 0〜30年 から選ぶドロップダウン
    return ft.Dropdown(
        filled=True,
        fill_color=ft.Colors.WHITE,
        label=f"{label}（年）",
        width=350,
        value=None if value is None else str(value),
        options=[
            ft.dropdown.Option(
                key=str(y),
                text="未経験（0年）" if y == 0 else f"{y}年",
            )
            for y in range(0, 31)
        ],
    )


def get_all_users():
    # 部員一覧を (id, データ) のリストで返す（学年→あだ名順）
    users = [(doc.id, doc.to_dict()) for doc in db.collection("users").get()]
    users.sort(
        key=lambda x: (x[1].get("grade", ""), x[1].get("nickname", ""))
    )
    return users


# ==========================================
# 出席率を計算
# ==========================================

def calculate_attendance_rate(user_id):

    docs = find("attendance", "user_id", user_id)

    total = len(docs)

    if total == 0:
        return 0.0

    attended = sum(
        1
        for d in docs
        if d.to_dict().get("status") in ("出席", "遅刻", "早退")
    )

    return attended / total


# ==========================================
# 合宿の出欠を取得
# 未設定の場合は「来ない」扱い（安全側）
# ドキュメントIDは「合宿の種類_ユーザーID」
# ==========================================

def get_camp_attendance(camp_type, user_id):

    doc = (
        db.collection("camp_attendance")
        .document(f"{camp_type}_{user_id}")
        .get()
    )

    return bool(doc.to_dict().get("attending")) if doc.exists else False


# ★合宿の日程（管理者が設定）。未設定なら (None, 7) を返す
DEFAULT_CAMP_DAYS = 7


def get_camp_schedule(camp_type):
    doc = db.collection("settings").document("camp").get()
    data = (doc.to_dict() or {}).get(camp_type) if doc.exists else None

    if not data:
        return None, DEFAULT_CAMP_DAYS

    start = datetime.datetime.strptime(data["start"], "%Y/%m/%d").date()
    return start, int(data["days"])


def camp_day_label(start, day):
    # 日程が設定されていれば「2日目（3/5 金）」、なければ「2日目」
    if start is None:
        return f"{day}日目"
    d = start + datetime.timedelta(days=day - 1)
    return f"{day}日目（{d.month}/{d.day} {WEEKDAYS[d.weekday()]}）"


def camp_schedule_text(camp_type):
    start, days = get_camp_schedule(camp_type)
    if start is None:
        return "日程：まだ設定されていません"
    end = start + datetime.timedelta(days=days - 1)
    return (
        f"日程：{start.month}/{start.day}（{WEEKDAYS[start.weekday()]}）"
        f"〜{end.month}/{end.day}（{WEEKDAYS[end.weekday()]}）"
    )


def camp_period_text(data, start):
    # 途中参加・途中帰りの人だけ「2日目から」「3日目まで」を返す（全日なら空文字）
    arrive = data.get("arrive_day") or 1
    leave = data.get("leave_day")

    texts = []
    if arrive > 1:
        texts.append(f"{camp_day_label(start, arrive)}から")
    if leave:
        texts.append(f"{camp_day_label(start, leave)}まで")
    return " ".join(texts)


# ==========================================
# ★新規：曲の難易度と楽器歴
#
# 曲ごとに「フルート難易度」「ピッコロ難易度」を 1〜5 で設定する。
# 難易度ごとに「これくらいの経験年数があれば安心」という目安を決め、
# 本人の年数 ÷ 目安年数 を「経験の合い具合（0〜1）」として使う。
# ==========================================

DIFFICULTY_LABELS = {
    1: "1（やさしい）",
    2: "2",
    3: "3（ふつう）",
    4: "4",
    5: "5（むずかしい）",
}

DEFAULT_DIFFICULTY = 3

# 難易度ごとの目安年数（ここを変えると基準を調整できる）
FLUTE_YEARS_NEEDED = {1: 0, 2: 1, 3: 3, 4: 5, 5: 7}
PICCOLO_YEARS_NEEDED = {1: 0, 2: 1, 3: 2, 4: 3, 5: 4}

# 難易度4以上のパートは、目安年数の半分未満の人を入れない
# （0 にするとこの制限はなくなる）
HARD_DIFFICULTY = 4
MIN_FIT_FOR_HARD = 0.5

# スコアの重み（出席率 ＞ 希望度 ≧ 経験 ＞ 学年）
# どれも 0〜1 にそろえてから重みをかける
WEIGHT_ATTENDANCE = 4
WEIGHT_PREFERENCE = 3
WEIGHT_EXPERIENCE = 3
WEIGHT_GRADE = 2


def is_piccolo_part(instrument, division):
    text = f"{instrument} {division}".lower()
    return "picc" in text or "ピッコロ" in text


def part_difficulty(song, instrument, division):
    # 1st は曲の難易度そのまま、2nd は −1、3rd は −2（最低1）
    if is_piccolo_part(instrument, division):
        return int(song.get("piccolo_difficulty", DEFAULT_DIFFICULTY))

    base = int(song.get("flute_difficulty", DEFAULT_DIFFICULTY))
    d = division.lower()

    if d.startswith("2"):
        base -= 1
    elif d.startswith("3"):
        base -= 2

    return max(base, 1)


def experience_fit(user_data, piccolo, difficulty):
    # 経験の合い具合（0〜1）。楽器歴が未登録なら 0.5（ふつう）扱い
    key = "piccolo_years" if piccolo else "flute_years"
    table = PICCOLO_YEARS_NEEDED if piccolo else FLUTE_YEARS_NEEDED

    if key not in user_data:
        return 0.5

    needed = table.get(difficulty, 0)

    if needed == 0:
        return 1.0

    return min(int(user_data[key]) / needed, 1.0)


# ==========================================
# 自動割り振りアルゴリズム（★最適化版）
#
# 各「希望」に 0〜1 にそろえた4つの指標でスコアをつける：
#   出席率 / 希望度（第1=1.0 … 第4=0） / 経験の合い具合 / 学年
#
# 1) パート全体のスコア合計が一番大きくなる組み合わせを
#    「割り当て問題（ハンガリアン法）」で計算する
#    → 一人の第1希望のために二人が第4希望になる、
#      といった偏りを全体で見て避けられる
# 2) 定員から溢れた人・希望が全部入れない人は「降り」
#    「降り」を希望した人は、それより下の希望には入れない
# 3) 合宿に1人も来ない人しかいないパートができた場合、
#    そのパートを希望していた合宿参加者と入れ替える
#
# 結果は「確定」を押すまで保存されません。
# ==========================================

NOT_ALLOWED = -1_000_000  # この組み合わせは選ばせない


def auto_assign_song(song_id, event_type):

    from scipy.optimize import linear_sum_assignment

    song = db.collection("songs").document(song_id).get().to_dict() or {}

    # 定員の数だけ「席」をつくる（1st定員3 → 1st席が3つ）
    seats = []

    for inst in song.get("instruments", []):
        for d, c in zip(inst["divisions"], inst["capacities"]):
            for _ in range(int(c)):
                seats.append((inst["name"], d))

    camp_type = EVENT_TYPE_CAMP[event_type]

    user_prefs = {}

    for doc in find("part_preferences", "song_id", song_id):
        p = doc.to_dict()
        user_prefs[p["user_id"]] = p.get("choices", [])

    user_ids = list(user_prefs.keys())

    if not user_ids:
        return {}, {}

    camp_ok_map = {}
    score_map = {}   # (user_id, (楽器, 分割)) → スコア
    detail_map = {}  # 点数の内訳（理由の表示に使う）
    user_map = {}
    too_hard = set()  # 難易度に対して経験が足りず、対象外にした希望
    swapped = set()   # 合宿の調整で入れ替わった人

    for user_id in user_ids:

        user_doc = db.collection("users").document(user_id).get()
        user_data = user_doc.to_dict() if user_doc.exists else {}

        user_map[user_id] = user_data

        grade_score = GRADE_WEIGHT.get(user_data.get("grade", ""), 0) / 4
        attendance_rate = calculate_attendance_rate(user_id)

        camp_ok = get_camp_attendance(camp_type, user_id)
        camp_ok_map[user_id] = camp_ok

        for choice in sorted(user_prefs[user_id], key=lambda c: c["rank"]):

            rank = choice["rank"]
            instrument = choice["instrument"]
            division = choice["division"]

            # ★「降り」の希望を優先する
            # 降りより下に書いたパートには、空きがあっても入れない
            # （第1希望が降りなら必ず降り。第2希望が降りなら、
            # 　第1希望に入れなかったときは降り）
            if division == "降り":
                break

            piccolo = is_piccolo_part(instrument, division)
            difficulty = part_difficulty(song, instrument, division)
            fit = experience_fit(user_data, piccolo, difficulty)

            if difficulty >= HARD_DIFFICULTY and fit < MIN_FIT_FOR_HARD:
                too_hard.add((user_id, (instrument, division)))
                continue

            pref_score = max(4 - rank, 0) / 3

            score = (
                attendance_rate * WEIGHT_ATTENDANCE
                + pref_score * WEIGHT_PREFERENCE
                + fit * WEIGHT_EXPERIENCE
                + grade_score * WEIGHT_GRADE
            )

            key = (instrument, division)
            score_map[(user_id, key)] = score
            detail_map[(user_id, key)] = {
                "rank": rank,
                "attendance": attendance_rate,
                "pref": pref_score,
                "fit": fit,
                "grade": grade_score,
                "difficulty": difficulty,
                "piccolo": piccolo,
            }

    # 行 = 部員、列 = 席 ＋ 部員の人数ぶんの「降り」
    n_users = len(user_ids)
    n_cols = len(seats) + n_users

    matrix = []

    for user_id in user_ids:
        row = []
        for key in seats:
            row.append(score_map.get((user_id, key), NOT_ALLOWED))
        row.extend([0] * n_users)  # 降りはスコア0
        matrix.append(row)

    rows, cols = linear_sum_assignment(matrix, maximize=True)

    assigned = {}

    for r, c in zip(rows, cols):
        uid = user_ids[r]
        if c < len(seats) and matrix[r][c] > NOT_ALLOWED:
            assigned[uid] = seats[c]
        else:
            assigned[uid] = ("", "降り")

    slot_members = {}
    for uid, key in assigned.items():
        slot_members.setdefault(key, []).append(uid)

    # ---- 合宿カバレッジ修正パス ----

    for key, members in list(slot_members.items()):

        if key[1] == "降り" or not members:
            continue

        if any(camp_ok_map.get(m, False) for m in members):
            continue

        # このパートを希望していて、合宿に来る人
        swap_in = [
            uid
            for uid in user_ids
            if camp_ok_map.get(uid)
            and (uid, key) in score_map
            and assigned[uid] != key
            # ★今のパートで唯一の合宿参加者は動かさない
            # （動かすと、今度はそのパートに合宿参加者がいなくなる）
            and (
                assigned[uid][1] == "降り"
                or any(
                    camp_ok_map.get(m)
                    for m in slot_members[assigned[uid]]
                    if m != uid
                )
            )
        ]

        if not swap_in:
            # 合宿に来る候補が誰もいない場合は手動で調整
            continue

        swap_in.sort(key=lambda u: score_map[(u, key)], reverse=True)
        uid_new = swap_in[0]
        old_key = assigned[uid_new]

        uid_out = min(members, key=lambda u: score_map.get((u, key), 0))

        # 押し出された人は、入れ替え相手の元パートを希望していれば
        # そこへ、希望していなければ「降り」へ
        if old_key[1] == "降り" or (uid_out, old_key) in score_map:
            out_key = old_key
        else:
            out_key = ("", "降り")

        slot_members[key].remove(uid_out)
        slot_members[key].append(uid_new)
        if uid_new in slot_members.get(old_key, []):
            slot_members[old_key].remove(uid_new)
        slot_members.setdefault(out_key, []).append(uid_out)

        assigned[uid_new] = key
        assigned[uid_out] = out_key
        swapped.update((uid_new, uid_out))

    reasons = {
        uid: build_reason(
            uid,
            assigned,
            user_prefs[uid],
            user_map[uid],
            seats,
            score_map,
            detail_map,
            too_hard,
            swapped,
        )
        for uid in assigned
    }

    return assigned, reasons


# ==========================================
# ★割り振りの理由を文章にする
# 本人にも見せるので、他の人の名前や点数は入れない
# ==========================================

MAX_SCORE = (
    WEIGHT_ATTENDANCE + WEIGHT_PREFERENCE + WEIGHT_EXPERIENCE + WEIGHT_GRADE
)


def part_label(instrument, division):
    return "降り" if division == "降り" else f"{instrument} {division}"


def build_reason(
    uid, assigned, choices, user, seats, score_map, detail_map,
    too_hard, swapped,
):

    key = assigned[uid]
    detail = detail_map.get((uid, key))
    ranks = {(c["instrument"], c["division"]): c["rank"] for c in choices}
    my_rank = ranks.get(key)

    lines = []

    if uid in swapped:
        lines.append(
            "合宿に参加できる人が各パートに1人は必要なため、"
            "調整でこのパートになりました"
        )

    if detail:
        lines.append(
            f"第{detail['rank']}希望のパートです"
            f"（総合点 {score_map[(uid, key)]:.1f}／{MAX_SCORE}点）"
        )

        lines.append(
            f"・出席率 {detail['attendance']:.0%}"
            f" → {detail['attendance'] * WEIGHT_ATTENDANCE:.1f}"
            f"／{WEIGHT_ATTENDANCE}点"
        )
        lines.append(
            f"・希望度 第{detail['rank']}希望"
            f" → {detail['pref'] * WEIGHT_PREFERENCE:.1f}"
            f"／{WEIGHT_PREFERENCE}点"
        )

        piccolo = detail["piccolo"]
        name = "ピッコロ" if piccolo else "フルート"
        years = user.get("piccolo_years" if piccolo else "flute_years")
        needed = (PICCOLO_YEARS_NEEDED if piccolo else FLUTE_YEARS_NEEDED).get(
            detail["difficulty"], 0
        )
        experience = (
            "楽器歴が未登録のため半分で計算"
            if years is None
            else f"{name}歴{years}年（難易度{detail['difficulty']}の目安{needed}年）"
        )
        lines.append(
            f"・経験 {experience}"
            f" → {detail['fit'] * WEIGHT_EXPERIENCE:.1f}／{WEIGHT_EXPERIENCE}点"
        )
        lines.append(
            f"・学年 {GRADE_LABELS.get(user.get('grade', ''), '未登録')}"
            f" → {detail['grade'] * WEIGHT_GRADE:.1f}／{WEIGHT_GRADE}点"
        )

    # もっと上の希望にならなかった理由
    for choice in sorted(choices, key=lambda c: c["rank"]):

        wanted = (choice["instrument"], choice["division"])

        if wanted == key or (my_rank and choice["rank"] > my_rank):
            continue

        capacity = seats.count(wanted)
        holders = [u for u, k in assigned.items() if k == wanted]

        if (uid, wanted) in too_hard:
            why = "曲の難易度に対して、楽器歴が目安の半分に届かないため対象外です"
        elif capacity == 0:
            why = "今のパート編成にありません"
        elif uid in swapped:
            why = "合宿の参加者を各パートに入れる調整のためです"
        elif len(holders) < capacity:
            why = (
                "合宿の調整で空きが出ましたが、自動では入れ直していません"
                "（管理者が確認してください）"
            )
        elif all(
            score_map.get((u, wanted), 0) > score_map[(uid, wanted)]
            for u in holders
        ):
            why = f"定員{capacity}人が、総合点のより高い人で埋まりました"
        else:
            why = (
                f"定員{capacity}人に対し、全員の合計点が一番高くなる"
                "組み合わせを選んだ結果です"
            )

        lines.append(
            f"第{choice['rank']}希望（{part_label(*wanted)}）に"
            f"ならなかった理由：{why}"
        )

    if key[1] == "降り":
        lines.insert(
            0,
            f"第{my_rank}希望の「降り」を優先しました"
            if my_rank
            else "希望したパートに入れなかったため、降りになりました",
        )

    return "\n".join(lines)


# ==========================================
# 割り振り結果を確定保存
# ドキュメントIDは「曲ID_ユーザーID」
# ==========================================

def commit_assignments(song_id, assigned, reasons):

    batch = db.batch()

    for user_id, (instrument, division) in assigned.items():

        ref = db.collection("part_assignments").document(
            f"{song_id}_{user_id}"
        )

        batch.set(
            ref,
            {
                "song_id": song_id,
                "user_id": user_id,
                "instrument_name": instrument,
                "division": division,
                "reason": reasons.get(user_id, ""),
            },
        )

    batch.commit()


# ==========================================
# メイン（アクセスした人ごとに1回ずつ呼ばれる）
# ==========================================

def main(page: ft.Page):

    # ==========================================
    # ページ設定
    # ==========================================

    page.title = "BandMatch"
    page.bgcolor = ft.Colors.WHITE
    page.padding = 0

    # ★背景にドットを描いて、その上に画面の中身をのせる
    # （画像を並べる方法だと、iPhoneのSafariでは表示されないため、
    # 　「点線」を横に何本も引いてドットに見せている）
    def dot_background():
        paint = ft.Paint(
            color=DOT_COLOR,
            stroke_width=DOT_SIZE,
            stroke_cap=ft.StrokeCap.ROUND,
            stroke_dash_pattern=[0.01, DOT_GAP - 0.01],
            style=ft.PaintingStyle.STROKE,
        )
        half = DOT_GAP / 2
        return cv.Canvas(
            shapes=[
                cv.Line(half, y + half, 2600, y + half, paint=paint)
                for y in range(0, 1600, DOT_GAP)
            ],
            left=0,
            top=0,
            right=0,
            bottom=0,
        )

    def show_screen(content):
        page.add(
            ft.Stack(
                [
                    dot_background(),
                    ft.Container(
                        content=ft.Column(
                            [content],
                            alignment=page.vertical_alignment,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        padding=10,
                        left=0,
                        top=0,
                        right=0,
                        bottom=0,
                    ),
                ],
                expand=True,
            )
        )

    # ★スマホがダークモードだと文字が薄い灰色になり、
    # 　パステルの背景で読めなくなるので、常にライトモードにする
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(
        color_scheme=ft.ColorScheme(
            primary=NAVY,
            on_primary=ft.Colors.WHITE,
            secondary_container="#E3EFF7",
            on_secondary_container=NAVY,
            surface=ft.Colors.WHITE,
            surface_container_low=ft.Colors.WHITE,
            surface_container=ft.Colors.WHITE,
            surface_container_high=ft.Colors.WHITE,
            surface_container_highest=PALE,
            on_surface=TEXT_MAIN,
            on_surface_variant=TEXT_SUB,
            outline="#8790A8",
            outline_variant=LINE,
        ),
        filled_button_theme=ft.FilledButtonTheme(
            style=ft.ButtonStyle(
                shape=ft.RoundedRectangleBorder(radius=14)
            )
        ),
        outlined_button_theme=ft.OutlinedButtonTheme(
            style=ft.ButtonStyle(
                bgcolor=ft.Colors.WHITE,
                shape=ft.RoundedRectangleBorder(radius=14)
            )
        ),
    )

    # ★長押しメニューなどを日本語にする
    page.locale_configuration = ft.LocaleConfiguration(
        supported_locales=[ft.Locale("ja", "JP")],
        current_locale=ft.Locale("ja", "JP"),
    )

    # ★スマホで入力欄を長押ししたとき「貼り付け」が出るようにする
    # （ブラウザ標準のメニューを切ると、アプリ側のメニューが表示される）
    browser_menu = ft.BrowserContextMenu()

    async def enable_paste_menu():
        await browser_menu.disable()

    page.run_task(enable_paste_menu)
    page.horizontal_alignment = ft.CrossAxisAlignment.CENTER
    page.vertical_alignment = ft.MainAxisAlignment.CENTER

    # ==========================================
    # 現在ログインしているユーザー（セッション）
    # ==========================================

    current_user_id = None
    current_user_name = ""
    is_admin = False

    # ==========================================
    # ★画面の下のメニュー（ログイン中だけ表示）
    # ==========================================

    def set_nav(index):

        if index is None:
            page.navigation_bar = None
            return

        screens = [
            show_home,
            show_attendance_table,
            show_events,
            show_camp_survey,
            show_menu,
        ]

        page.navigation_bar = ft.NavigationBar(
            selected_index=index,
            bgcolor=ft.Colors.WHITE,
            elevation=8,
            on_change=lambda e: screens[int(e.control.selected_index)](),
            destinations=[
                ft.NavigationBarDestination(icon=icon, label=label)
                for icon, label in [
                    (ft.Icons.CALENDAR_MONTH_OUTLINED, "予定"),
                    (ft.Icons.GROUPS_OUTLINED, "みんな"),
                    (ft.Icons.MUSIC_NOTE_OUTLINED, "イベント"),
                    (ft.Icons.HOLIDAY_VILLAGE_OUTLINED, "合宿"),
                    (ft.Icons.MENU, "メニュー"),
                ]
            ],
        )

    # ★新規：難易度を選ぶドロップダウン（曲追加・パート決めで共通）
    def difficulty_dropdown(label, value, width=175):
        return ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label=label,
            width=width,
            value=str(value or DEFAULT_DIFFICULTY),
            options=[
                ft.dropdown.Option(key=str(k), text=v)
                for k, v in DIFFICULTY_LABELS.items()
            ],
        )

    # ==========================================
    # ログイン画面
    # ==========================================

    def show_login():

        nonlocal current_user_id, current_user_name, is_admin

        page.vertical_alignment = ft.MainAxisAlignment.CENTER

        # ログアウト時にセッションをリセット
        current_user_id = None
        current_user_name = ""
        is_admin = False

        set_nav(None)
        page.clean()

        title = ft.Text(
            "BandMatch",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        email = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="メールアドレス",
            width=350,
        )

        password = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="パスワード",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        message = ft.Text(
            "",
            size=14,
        )

        def login_click(e):

            nonlocal current_user_id, current_user_name, is_admin

            if email.value == "" and password.value == "":
                message.value = (
                    "メールアドレスとパスワードを入力してください！"
                )
                message.color = RED

            elif email.value == "":
                message.value = "メールアドレスを入力してください！"
                message.color = RED

            elif password.value == "":
                message.value = "パスワードを入力してください！"
                message.color = RED

            else:

                docs = []

                # ★コピペで前後に空白が入っていてもログインできるようにする
                for address in (email.value, email.value.strip()):
                    docs = docs or (
                        db.collection("users")
                        .where(filter=eq("email", address))
                        .limit(1)
                        .get()
                    )

                if docs and verify_password(
                    password.value, docs[0].to_dict().get("password")
                ):

                    user = docs[0].to_dict()

                    current_user_id = docs[0].id
                    current_user_name = display_name(user)
                    is_admin = bool(user.get("is_admin", False))

                    show_home()
                    return

                else:
                    message.value = (
                        "メールアドレスまたはパスワードが違います"
                    )
                    message.color = RED

            page.update()

        login_button = ft.FilledButton(
            "ログイン",
            width=350,
            height=50,
            on_click=login_click,
        )

        signup_button = ft.OutlinedButton(
            "新規登録",
            width=350,
            height=50,
            on_click=lambda e: show_signup(),
        )

        show_screen(
            ft.Column(
                controls=[
                    title,
                    email,
                    password,
                    message,
                    login_button,
                    signup_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=20,
            )
        )

    # ==========================================
    # 新規登録画面
    # ★変更：一番最初に登録した人を自動で管理者にする
    # （テスト管理者アカウントは削除）
    # ==========================================

    def show_signup():

        set_nav(None)
        page.clean()

        title = ft.Text(
            "BandMatch",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        signup_text = ft.Text(
            "アカウント新規作成",
            size=24,
        )

        grade_dropdown = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="学年",
            width=350,
            options=[
                ft.dropdown.Option(
                    key=code,
                    text=GRADE_LABELS[code],
                )
                for code in ["08", "07", "06", "05"]
            ],
        )

        name_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="氏名",
            hint_text="山田 太郎",
            width=350,
        )

        nickname_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="あだ名",
            hint_text="たろちゃん",
            width=350,
        )

        # ★新規：フルート歴・ピッコロ歴（年数）
        # （入力ではなく、0〜30年から選ぶ方式）
        flute_years_field = years_dropdown("フルート歴", None)
        piccolo_years_field = years_dropdown("ピッコロ歴", None)

        signup_email = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="メールアドレス",
            width=350,
        )

        signup_password = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="パスワード",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        signup_password_confirm = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="パスワード（確認）",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        # ★新規：サークルの合言葉
        passcode_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="サークルの合言葉",
            hint_text="部員から教えてもらった合言葉",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        signup_message = ft.Text(
            "",
            size=14,
        )

        def create_account(e):

            # ★コピペで前後に入った空白を取りのぞく
            signup_email.value = (signup_email.value or "").strip()

            if grade_dropdown.value is None:
                signup_message.value = "学年を選択してください！"
                signup_message.color = RED

            elif name_field.value == "":
                signup_message.value = "氏名を入力してください！"
                signup_message.color = RED

            elif nickname_field.value == "":
                signup_message.value = "あだ名を入力してください！"
                signup_message.color = RED

            elif (flute_years_field.value or "") == "":
                signup_message.value = "フルート歴を選んでください！"
                signup_message.color = RED

            elif (piccolo_years_field.value or "") == "":
                signup_message.value = (
                    "ピッコロ歴を選んでください！（未経験なら「未経験」）"
                )
                signup_message.color = RED

            elif int(piccolo_years_field.value) > int(flute_years_field.value):
                signup_message.value = (
                    "ピッコロ歴がフルート歴より長くなっています！"
                )
                signup_message.color = RED

            elif signup_email.value == "":
                signup_message.value = "メールアドレスを入力してください！"
                signup_message.color = RED

            elif signup_password.value == "":
                signup_message.value = "パスワードを入力してください！"
                signup_message.color = RED

            elif signup_password_confirm.value == "":
                signup_message.value = (
                    "パスワード（確認）を入力してください！"
                )
                signup_message.color = RED

            elif signup_password.value != signup_password_confirm.value:
                signup_message.value = "パスワードが一致しません！"
                signup_message.color = RED

            else:

                # 部員がまだ1人もいなければ、この人を管理者にする
                # （最初の1人だけは合言葉なしで登録できる）
                is_first_user = (
                    len(db.collection("users").limit(1).get()) == 0
                )

                club_passcode = get_club_passcode()
                entered_passcode = (passcode_field.value or "").strip()

                already = (
                    db.collection("users")
                    .where(filter=eq("email", signup_email.value))
                    .limit(1)
                    .get()
                )

                # ★新規：合言葉のチェック
                # （メールアドレスの重複チェックより先に行い、
                # 　部外者に登録済みかどうかを知られないようにする）
                if not is_first_user and club_passcode == "":

                    signup_message.value = (
                        "合言葉がまだ設定されていません。"
                        "管理者に連絡してください"
                    )
                    signup_message.color = RED

                elif not is_first_user and entered_passcode != club_passcode:

                    signup_message.value = "合言葉が違います！"
                    signup_message.color = RED

                elif already:

                    signup_message.value = (
                        "このメールアドレスは既に登録されています！"
                    )
                    signup_message.color = RED

                else:

                    db.collection("users").add(
                        {
                            "grade": grade_dropdown.value,
                            "name": name_field.value,
                            "nickname": nickname_field.value,
                            "flute_years": int(flute_years_field.value),
                            "piccolo_years": int(piccolo_years_field.value),
                            "email": signup_email.value,
                            "password": hash_password(
                                signup_password.value
                            ),
                            "is_admin": is_first_user,
                        }
                    )

                    if is_first_user:
                        signup_message.value = (
                            "最初のアカウントなので、"
                            "管理者として作成しました！"
                        )
                    else:
                        signup_message.value = "アカウントを作成しました！"

                    signup_message.color = TEXT_OK

            page.update()

        create_button = ft.FilledButton(
            "アカウント作成",
            width=350,
            height=50,
            on_click=create_account,
        )

        back_button = ft.OutlinedButton(
            "ログインに戻る",
            width=350,
            height=50,
            on_click=lambda e: show_login(),
        )

        show_screen(
            ft.Column(
                controls=[
                    title,
                    signup_text,
                    grade_dropdown,
                    name_field,
                    nickname_field,
                    flute_years_field,
                    piccolo_years_field,
                    signup_email,
                    signup_password,
                    signup_password_confirm,
                    passcode_field,
                    signup_message,
                    create_button,
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=20,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 管理者画面（練習日登録）
    # ==========================================

    def show_admin():

        if not is_admin:
            show_home()
            return

        set_nav(4)
        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        admin_title = ft.Text(
            "BandMatch",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        admin_text = ft.Text(
            "練習日を登録",
            size=24,
        )

        # ★変更：練習日・時間・場所はタップで選ぶ方式

        today = datetime.date.today()

        def num_options(values, suffix=""):
            return [
                ft.dropdown.Option(key=str(v), text=f"{v}{suffix}")
                for v in values
            ]

        year_dd = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="年",
            width=110,
            value=str(today.year),
            options=num_options(range(today.year, today.year + 2)),
        )

        month_dd = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="月",
            width=105,
            value=str(today.month),
            options=num_options(range(1, 13)),
        )

        day_dd = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="日",
            width=105,
            value=str(today.day),
        )

        weekday_text = ft.Text("", size=14, color=TEXT_SUB)

        def refresh_days(e=None):
            # 月によって日数が変わる（2月は28/29日まで など）
            y, m = int(year_dd.value), int(month_dd.value)
            last = calendar.monthrange(y, m)[1]
            day_dd.options = num_options(range(1, last + 1))
            if int(day_dd.value or 1) > last:
                day_dd.value = str(last)
            d = datetime.date(y, m, int(day_dd.value))
            weekday_text.value = "（" + "月火水木金土日"[d.weekday()] + "曜日）"
            page.update()

        year_dd.on_select = refresh_days
        month_dd.on_select = refresh_days
        day_dd.on_select = refresh_days

        # 7:00〜22:30 を15分刻みで
        time_options = [
            ft.dropdown.Option(f"{h:02d}:{m:02d}")
            for h in range(7, 23)
            for m in (0, 15, 30, 45)
        ]

        start_dd = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="開始時間",
            width=170,
            value="18:00",
            options=time_options,
        )

        end_dd = ft.Dropdown(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="終了時間",
            width=170,
            value="21:00",
            options=time_options,
        )

        # 場所：登録済みの場所から選ぶ ＋ 新しく追加できる
        location_dd = ft.Dropdown(
            label="場所",
            width=350,
            filled=True,
            fill_color=ft.Colors.WHITE,
        )

        def refresh_locations(selected=None):
            locations = get_practice_locations()
            location_dd.options = [
                ft.dropdown.Option(loc) for loc in locations
            ]
            location_dd.value = selected or (
                locations[0] if locations else None
            )

        refresh_locations()

        new_location_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="新しい場所",
            hint_text="例：900番講堂",
            width=240,
        )

        def add_location(e):
            name = (new_location_field.value or "").strip()
            if name == "":
                message.value = "追加する場所の名前を入力してください！"
                message.color = RED
            else:
                locations = get_practice_locations()
                if name not in locations:
                    locations.append(name)
                    db.collection("settings").document("practice").set(
                        {"locations": locations}, merge=True
                    )
                refresh_locations(name)
                new_location_field.value = ""
                message.value = f"「{name}」を場所に追加しました！"
                message.color = TEXT_OK
            page.update()

        add_location_row = ft.Row(
            [
                new_location_field,
                ft.OutlinedButton("＋ 追加", on_click=add_location),
            ],
            spacing=10,
            alignment=ft.MainAxisAlignment.CENTER,
        )

        content_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="練習内容",
            hint_text="コンクール曲の合奏",
            width=350,
            multiline=True,
            min_lines=3,
        )

        message = ft.Text(
            "",
            size=14,
        )

        def register_practice(e):

            date_value = (
                f"{int(year_dd.value):04d}/"
                f"{int(month_dd.value):02d}/"
                f"{int(day_dd.value):02d}"
            )

            if end_dd.value <= start_dd.value:
                message.value = "終了時間は開始時間より後にしてください！"
                message.color = RED

            elif location_dd.value is None:
                message.value = "場所を選んでください！"
                message.color = RED

            else:

                db.collection("practices").add(
                    {
                        "date": date_value,
                        "start_time": start_dd.value,
                        "end_time": end_dd.value,
                        "location": location_dd.value,
                        "content": content_field.value,
                    }
                )

                message.value = (
                    f"{date_value} {start_dd.value}〜{end_dd.value}"
                    f"（{location_dd.value}）を登録しました！"
                )
                message.color = TEXT_OK

            page.update()

        register_button = ft.FilledButton(
            "練習日を登録",
            width=350,
            height=50,
            on_click=register_practice,
        )

        back_button = ft.OutlinedButton(
            "メニューに戻る",
            width=350,
            height=50,
            on_click=lambda e: show_menu(),
        )

        show_screen(
            ft.Column(
                controls=[
                    admin_title,
                    admin_text,
                    ft.Text("練習日", size=16, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [year_dd, month_dd, day_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    weekday_text,
                    ft.Text("時間", size=16, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [start_dd, end_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    ft.Text("場所", size=16, weight=ft.FontWeight.BOLD),
                    location_dd,
                    add_location_row,
                    content_field,
                    message,
                    register_button,
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

        refresh_days()

    # ==========================================
    # 合宿の出欠設定（ユーザー本人のみ）
    # ==========================================

    def show_camp_survey():

        set_nav(3)
        page.clean()

        controls = [
            ft.Text(
                "合宿の出欠設定",
                size=22,
                weight=ft.FontWeight.BOLD,
            ),
            ft.Text(
                "※合宿ごとに「保存する」を押すと登録されます。\n"
                "　自動パート決めの際に考慮されます",
                size=12,
                bgcolor=ft.Colors.WHITE,
                color=TEXT_SUB,
            ),
        ]

        def camp_card(camp_type):

            ref = db.collection("camp_attendance").document(
                f"{camp_type}_{current_user_id}"
            )
            doc = ref.get()
            saved = doc.to_dict() if doc.exists else None

            start, days = get_camp_schedule(camp_type)

            state_text = ft.Text("", size=14, weight=ft.FontWeight.BOLD)

            def show_saved_state(data):
                if data is None:
                    state_text.value = "⚠ まだ回答していません"
                    state_text.color = TEXT_WARN
                    return
                if data.get("attending"):
                    period = camp_period_text(data, start)
                    label = f"参加（{period}）" if period else "参加（全日）"
                else:
                    label = "不参加"
                state_text.value = f"✅ 登録済み：{label}"
                state_text.color = TEXT_OK

            show_saved_state(saved)

            data = saved or {}

            sw = ft.Switch(
                label="参加する（来るならON）",
                value=bool(data.get("attending")),
            )

            # ★途中参加・途中帰りの日にち
            arrive_dd = ft.Dropdown(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label="いつから",
                width=310,
                value=str(min(data.get("arrive_day") or 1, days)),
                options=[
                    ft.dropdown.Option(
                        key=str(d),
                        text=(
                            "最初から"
                            if d == 1
                            else f"{camp_day_label(start, d)}から途中参加"
                        ),
                    )
                    for d in range(1, days + 1)
                ],
            )

            saved_leave = data.get("leave_day")

            leave_dd = ft.Dropdown(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label="いつまで",
                width=310,
                value=(
                    str(saved_leave)
                    if saved_leave and saved_leave < days
                    else "end"
                ),
                options=[
                    *[
                        ft.dropdown.Option(
                            key=str(d),
                            text=f"{camp_day_label(start, d)}で帰る",
                        )
                        for d in range(1, days)
                    ],
                    ft.dropdown.Option(key="end", text="最後まで"),
                ],
            )

            period_column = ft.Column(
                [arrive_dd, leave_dd],
                spacing=10,
                visible=bool(sw.value),
            )

            def changed(e):
                period_column.visible = bool(sw.value)
                state_text.value = "⚠ 変更はまだ保存されていません"
                state_text.color = TEXT_WARN
                page.update()

            sw.on_change = changed
            arrive_dd.on_select = changed
            leave_dd.on_select = changed

            def save(e):

                attending = bool(sw.value)
                arrive = int(arrive_dd.value)
                leave = None if leave_dd.value == "end" else int(leave_dd.value)

                if attending and leave and leave < arrive:
                    state_text.value = "⚠ 帰る日が参加する日より前になっています！"
                    state_text.color = RED
                    page.update()
                    return

                new_data = {
                    "camp_type": camp_type,
                    "user_id": current_user_id,
                    "attending": attending,
                    "arrive_day": arrive if attending else None,
                    "leave_day": leave if attending else None,
                }

                ref.set(new_data)
                show_saved_state(new_data)
                page.update()

            return ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            CAMP_LABELS[camp_type],
                            size=18,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            camp_schedule_text(camp_type),
                            size=13,
                            color=TEXT_SUB,
                        ),
                        state_text,
                        sw,
                        period_column,
                        ft.FilledButton(
                            f"{CAMP_LABELS[camp_type]}の出欠を保存する",
                            width=310,
                            height=46,
                            on_click=save,
                        ),
                    ],
                    spacing=10,
                ),
                width=350,
                padding=16,
                bgcolor=ft.Colors.WHITE,
                border_radius=14,
                border=ft.Border.all(1, LINE),
            )

        controls += [
            ft.OutlinedButton(
                "みんなの参加予定を見る",
                width=350,
                height=46,
                on_click=lambda e: show_camp_members(),
            ),
            camp_card("spring"),
            camp_card("summer"),
        ]

        show_screen(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 合宿に誰が来るか一覧（★部員も見られる。日程の設定は管理者のみ）
    # ==========================================

    def show_camp_members():

        set_nav(3)
        page.clean()

        users = get_all_users()

        existing_map = {}

        for doc in db.collection("camp_attendance").get():
            c = doc.to_dict()
            existing_map[(c["camp_type"], c["user_id"])] = c

        controls = [
            ft.Text(
                "合宿に来る人",
                size=22,
                weight=ft.FontWeight.BOLD,
            ),
        ]

        for camp_type in ["spring", "summer"]:

            controls.append(
                ft.Text(
                    f"【{CAMP_LABELS[camp_type]}】",
                    size=18,
                    weight=ft.FontWeight.BOLD,
                )
            )

            if not users:
                controls.append(
                    ft.Text("部員が登録されていません", size=13)
                )

            controls.append(ft.Text(camp_schedule_text(camp_type), size=14))

            if is_admin:
                controls.append(
                    ft.OutlinedButton(
                        "日程を設定（管理者）",
                        on_click=(
                            lambda e, t=camp_type: show_camp_date_dialog(t)
                        ),
                    )
                )

            start, _ = get_camp_schedule(camp_type)

            attending_names = []
            partial_lines = []
            absent_names = []
            unanswered_names = []

            for user_id, user in users:

                name = display_name(user)
                answer = existing_map.get((camp_type, user_id))

                if answer is None:
                    unanswered_names.append(name)
                elif not answer.get("attending"):
                    absent_names.append(name)
                else:
                    period = camp_period_text(answer, start)
                    if period:
                        partial_lines.append(f"・{name}：{period}")
                    else:
                        attending_names.append(name)

            for label, names in [
                ("全日参加", attending_names),
                ("途中参加・途中で帰る", partial_lines),
                ("不参加", absent_names),
                ("未回答", unanswered_names),
            ]:
                separator = "\n" if names is partial_lines else "、"
                controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    f"{label}（{len(names)}人）",
                                    size=14,
                                    weight=ft.FontWeight.BOLD,
                                ),
                                ft.Text(
                                    separator.join(names) if names else "なし",
                                    size=14,
                                ),
                            ],
                            spacing=2,
                        ),
                        width=350,
                        padding=10,
                        bgcolor=ft.Colors.WHITE,
                        border_radius=14,
                    )
                )

        controls.append(
            ft.OutlinedButton(
                "戻る",
                width=350,
                height=50,
                on_click=lambda e: show_camp_survey(),
            )
        )

        show_screen(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ★合宿の日程を設定するダイアログ（管理者）
    # ==========================================

    def show_camp_date_dialog(camp_type):

        if not is_admin:
            return

        start, days = get_camp_schedule(camp_type)
        today = datetime.date.today()
        base = start or today

        def dropdown(label, value, values, suffix=""):
            return ft.Dropdown(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label=label,
                width=110,
                value=str(value),
                options=[
                    ft.dropdown.Option(key=str(v), text=f"{v}{suffix}")
                    for v in values
                ],
            )

        first_year = min(base.year, today.year)
        year_dd = dropdown(
            "年", base.year, range(first_year, today.year + 2)
        )
        month_dd = dropdown("月", base.month, range(1, 13), "月")
        day_dd = dropdown("初日", base.day, range(1, 32), "日")
        days_dd = dropdown(
            "日数", days if start else 4, range(2, 11), "日間"
        )

        message = ft.Text("", size=13, color=RED)

        def save(e):
            try:
                new_start = datetime.date(
                    int(year_dd.value), int(month_dd.value), int(day_dd.value)
                )
            except ValueError:
                message.value = "存在しない日付です！"
                page.update()
                return

            db.collection("settings").document("camp").set(
                {
                    camp_type: {
                        "start": new_start.strftime("%Y/%m/%d"),
                        "days": int(days_dd.value),
                    }
                },
                merge=True,
            )
            dialog.open = False
            page.update()
            show_camp_members()

        def cancel(e):
            dialog.open = False
            page.update()

        dialog = ft.AlertDialog(
            title=ft.Text(
                f"{CAMP_LABELS[camp_type]}の日程",
                size=20,
                weight=ft.FontWeight.BOLD,
            ),
            content=ft.Column(
                [
                    ft.Row([year_dd, month_dd], spacing=10),
                    ft.Row([day_dd, days_dd], spacing=10),
                    message,
                ],
                tight=True,
                width=230,
            ),
            actions=[
                ft.TextButton("保存する", on_click=save),
                ft.TextButton("キャンセル", on_click=cancel),
            ],
            actions_alignment=ft.MainAxisAlignment.CENTER,
        )

        page.show_dialog(dialog)

    # ==========================================
    # ★みんなの出欠一覧（部員 × 練習日の表）
    # ==========================================

    def show_attendance_table(year=None, month=None):

        today = datetime.date.today()
        year = year or today.year
        month = month or today.month

        set_nav(1)
        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        users = get_all_users()

        month_prefix = f"{year:04d}/{month:02d}/"
        practices = [
            (doc.id, doc.to_dict()) for doc in db.collection("practices").get()
        ]
        practices = [
            p for p in practices if p[1].get("date", "").startswith(month_prefix)
        ]
        practices.sort(key=lambda p: (p[1]["date"], p[1].get("start_time", "")))

        def move(diff):
            index = year * 12 + (month - 1) + diff
            show_attendance_table(index // 12, index % 12 + 1)

        HEAD_H, ROW_H, NAME_W, CELL_W = 48, 42, 92, 54

        def cell(content, width, height, bg=None):
            return ft.Container(
                content=content,
                width=width,
                height=height,
                bgcolor=bg,
                alignment=ft.Alignment(0, 0),
                border=ft.Border.all(0.5, LINE),
            )

        def two_lines(top, bottom, color=TEXT_MAIN):
            lines = [
                ft.Text(top, size=14, weight=ft.FontWeight.BOLD, color=color)
            ]
            if bottom:
                lines.append(ft.Text(bottom, size=11, color=color))
            return ft.Column(
                lines,
                spacing=0,
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            )

        # 名前の列は固定し、日付の列だけ横にスクロールできるようにする
        name_cells = [
            cell(ft.Text("名前", size=13), NAME_W, HEAD_H, PALE),
            cell(ft.Text("来る人数", size=13), NAME_W, ROW_H, PALE),
        ]

        for user_id, user in users:
            name_cells.append(
                cell(
                    ft.Text(
                        display_name(user),
                        size=13,
                        max_lines=2,
                        text_align=ft.TextAlign.CENTER,
                        weight=(
                            ft.FontWeight.BOLD
                            if user_id == current_user_id
                            else ft.FontWeight.NORMAL
                        ),
                    ),
                    NAME_W,
                    ROW_H,
                    "#E3EFF7" if user_id == current_user_id else None,
                )
            )

        day_columns = []

        for practice_id, practice in practices:

            answers = {
                d.to_dict()["user_id"]: d.to_dict()
                for d in find("attendance", "practice_id", practice_id)
            }
            coming = sum(
                1
                for user_id, _ in users
                if answers.get(user_id, {}).get("status")
                in ("出席", "遅刻", "早退")
            )

            date = datetime.datetime.strptime(practice["date"], "%Y/%m/%d")

            column = [
                cell(
                    two_lines(
                        f"{date.month}/{date.day}", WEEKDAYS[date.weekday()]
                    ),
                    CELL_W,
                    HEAD_H,
                    PALE,
                ),
                cell(ft.Text(f"{coming}人", size=13), CELL_W, ROW_H, PALE),
            ]

            for user_id, _ in users:
                answer = answers.get(user_id)
                if answer is None:
                    column.append(cell(ft.Text("−", size=14), CELL_W, ROW_H))
                    continue
                status = answer.get("status")
                column.append(
                    cell(
                        two_lines(
                            STATUS_MARKS.get(status, ""),
                            answer.get("time"),
                            STATUS_TEXT_COLORS.get(status, TEXT_MAIN),
                        ),
                        CELL_W,
                        ROW_H,
                        STATUS_COLORS.get(status),
                    )
                )

            day_columns.append(ft.Column(column, spacing=0))

        if practices:
            table = ft.Row(
                [
                    ft.Column(name_cells, spacing=0),
                    ft.Row(
                        day_columns,
                        spacing=0,
                        scroll=ft.ScrollMode.AUTO,
                        expand=True,
                    ),
                ],
                spacing=0,
                width=CONTENT_WIDTH,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
        else:
            table = ft.Text("この月の練習はまだ登録されていません", size=14)

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        "みんなの出欠",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Row(
                        [
                            ft.IconButton(
                                icon=ft.Icons.CHEVRON_LEFT,
                                on_click=lambda e: move(-1),
                            ),
                            ft.Text(
                                f"{year}年{month}月",
                                size=18,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.CHEVRON_RIGHT,
                                on_click=lambda e: move(1),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        width=CONTENT_WIDTH,
                    ),
                    ft.Text(
                        "出=出席　遅=遅刻（到着時間）　早=早退（帰る時間）\n"
                        "欠=欠席　−=未回答　／　表は横にスクロールできます",
                        size=12,
                        bgcolor=ft.Colors.WHITE,
                        color=TEXT_SUB,
                    ),
                    ft.Container(content=table, bgcolor=ft.Colors.WHITE),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 管理者管理（管理者の追加・削除）
    # 代替わりの際、新しい執行代を管理者にできる
    # ==========================================

    def show_admin_management():

        if not is_admin:
            show_home()
            return

        set_nav(4)
        page.clean()

        users = get_all_users()

        controls = [
            ft.Text(
                "管理者管理",
                size=22,
                weight=ft.FontWeight.BOLD,
            ),
            ft.Text(
                "※代替わりの際は、新しい執行代をONにしてください",
                size=12,
                bgcolor=ft.Colors.WHITE,
                color=TEXT_SUB,
            ),
        ]

        if not users:
            controls.append(
                ft.Text("部員が登録されていません", size=14)
            )

        switches = {}

        for user_id, user in users:

            grade_label = GRADE_LABELS.get(user.get("grade", ""), "")

            sw = ft.Switch(
                label=f"{display_name(user)}（{grade_label}）　管理者ならON",
                value=bool(user.get("is_admin", False)),
            )

            switches[user_id] = sw
            controls.append(sw)

        message = ft.Text("", size=14)

        def save(e):

            nonlocal is_admin

            # ★追加：管理者が0人になるのを防ぐ
            if not any(sw.value for sw in switches.values()):
                message.value = "管理者を最低1人は残してください！"
                message.color = RED
                page.update()
                return

            batch = db.batch()

            for user_id, sw in switches.items():
                batch.update(
                    db.collection("users").document(user_id),
                    {"is_admin": bool(sw.value)},
                )

            batch.commit()

            # 自分自身の権限が変わった場合はセッションにも反映
            if current_user_id in switches:
                is_admin = bool(switches[current_user_id].value)

            message.value = "保存しました！"
            message.color = TEXT_OK
            page.update()

        controls.append(
            ft.FilledButton(
                "保存する",
                width=350,
                height=50,
                on_click=save,
            )
        )

        controls.append(message)

        controls.append(
            ft.OutlinedButton(
                "メニューに戻る",
                width=350,
                height=50,
                on_click=lambda e: show_menu(),
            )
        )

        show_screen(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ★新規：サークルの合言葉の設定（管理者）
    # ==========================================

    def show_passcode_settings():

        if not is_admin:
            show_home()
            return

        set_nav(4)
        page.clean()

        current = get_club_passcode()

        current_text = ft.Text(
            f"現在の合言葉：{current}" if current else "現在の合言葉：（未設定）",
            size=16,
        )

        new_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="新しい合言葉",
            hint_text="4文字以上",
            width=350,
        )

        message = ft.Text("", size=14)

        def save(e):

            value = (new_field.value or "").strip()

            if len(value) < 4:
                message.value = "合言葉は4文字以上にしてください！"
                message.color = RED

            else:
                db.collection("settings").document("club").set(
                    {"passcode": value}
                )

                current_text.value = f"現在の合言葉：{value}"
                new_field.value = ""

                message.value = "合言葉を保存しました！"
                message.color = TEXT_OK

            page.update()

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        "合言葉の設定",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "※新規登録のときに必要になります。部員にだけ伝えてください。\n"
                        "※変更しても、登録済みの部員はそのままログインできます",
                        size=12,
                        bgcolor=ft.Colors.WHITE,
                        color=TEXT_SUB,
                    ),
                    current_text,
                    new_field,
                    ft.FilledButton(
                        "保存する",
                        width=350,
                        height=50,
                        on_click=save,
                    ),
                    message,
                    ft.OutlinedButton(
                        "メニューに戻る",
                        width=350,
                        height=50,
                        on_click=lambda e: show_menu(),
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # イベント一覧画面
    # ==========================================

    def show_events():

        set_nav(2)
        page.clean()

        title = ft.Text(
            "イベント",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        buttons = []

        for ev_type, ev_name in EVENT_TYPE_LABELS.items():

            buttons.append(
                ft.FilledButton(
                    f"{ev_name} ▶",
                    width=350,
                    height=50,
                    on_click=(lambda e, t=ev_type: show_event_detail(t)),
                )
            )

        show_screen(
            ft.Column(
                controls=[title, *buttons],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=20,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # イベント詳細（セトリ表示）画面
    # ==========================================

    def show_event_detail(event_type):

        page.clean()

        event = db.collection("events").document(event_type).get().to_dict()
        event_name = event["name"] if event else EVENT_TYPE_LABELS[event_type]

        parts = [
            (doc.id, doc.to_dict())
            for doc in find("event_parts", "event_id", event_type)
        ]
        parts.sort(key=lambda x: x[1]["sort_order"])

        section_controls = []

        # 「通常」カテゴリの曲は 1. 2. 3. と通し番号で表示
        normal_song_number = 1

        for part_id, part in parts:

            label = part["label"]

            songs = [
                (doc.id, doc.to_dict())
                for doc in find("songs", "event_part_id", part_id)
            ]
            songs.sort(key=lambda x: x[1]["sort_order"])

            # 「通常」は見出しを出さず番号だけで表示する
            if label != "通常":
                section_controls.append(
                    ft.Text(
                        f"【{label}】",
                        size=18,
                        weight=ft.FontWeight.BOLD,
                    )
                )

            if not songs:
                section_controls.append(
                    ft.Text(
                        "　（曲がまだ登録されていません）",
                        size=13,
                        color=TEXT_SUB,
                    )
                )

            for song_id, song in songs:

                if label == "通常":
                    display_text = f"{normal_song_number}. {song['title']}"
                    normal_song_number += 1
                else:
                    display_text = f"・{song['title']}"

                section_controls.append(
                    ft.TextButton(
                        display_text,
                        on_click=(
                            lambda e, sid=song_id:
                                show_song_detail(sid, event_type)
                        ),
                    )
                )

            if is_admin:
                section_controls.append(
                    ft.OutlinedButton(
                        "＋ 曲を追加（管理者）",
                        on_click=(
                            lambda e, pid=part_id:
                                show_add_song_dialog(pid, event_type)
                        ),
                    )
                )

            section_controls.append(ft.Divider())

        title = ft.Text(
            f"{event_name}",
            size=28,
            weight=ft.FontWeight.BOLD,
        )

        back_button = ft.OutlinedButton(
            "イベント一覧に戻る",
            width=350,
            height=50,
            on_click=lambda e: show_events(),
        )

        show_screen(
            ft.Column(
                controls=[
                    title,
                    ft.Container(
                        content=ft.Column(
                            section_controls,
                            spacing=10,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        width=350,
                        padding=14,
                        bgcolor=ft.Colors.WHITE,
                        border_radius=14,
                        border=ft.Border.all(1, LINE),
                    ),
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 曲を追加するダイアログ（管理者）
    # パート編成は曲のドキュメントの中に
    # instruments（リスト）としてまとめて保存する
    # ==========================================

    def show_add_song_dialog(event_part_id, event_type):

        if not is_admin:
            show_home()
            return

        title_field = ft.TextField(
            filled=True,
            fill_color=ft.Colors.WHITE,
            label="曲名",
            width=350,
        )

        # ★新規：フルート・ピッコロの難易度
        flute_diff_dd = difficulty_dropdown("フルート難易度", None)
        piccolo_diff_dd = difficulty_dropdown("ピッコロ難易度", None)

        instrument_rows = []
        instrument_column = ft.Column(spacing=10)

        message = ft.Text("", size=13)

        def add_instrument_row(e=None):

            name_field = ft.TextField(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label="楽器名",
                hint_text="Flute",
                width=160,
            )

            divisions_field = ft.TextField(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label="分割:定員",
                hint_text="1st:3,2nd:3,Picc:1",
                width=220,
            )

            instrument_rows.append((name_field, divisions_field))

            instrument_column.controls.append(
                ft.Row(
                    [name_field, divisions_field],
                    spacing=10,
                )
            )

            page.update()

        add_instrument_row()

        def save_song(e):

            if title_field.value == "":
                message.value = "曲名を入力してください！"
                message.color = RED
                page.update()
                return

            instruments_data = []

            for name_field, divisions_field in instrument_rows:

                if name_field.value == "" or divisions_field.value == "":
                    continue

                divisions = []
                capacities = []

                try:
                    for pair in divisions_field.value.split(","):
                        div, cap = pair.split(":")
                        divisions.append(div.strip())
                        capacities.append(int(cap.strip()))
                except ValueError:
                    message.value = (
                        f"{name_field.value} の分割の書き方が"
                        "正しくありません"
                        "（例: 1st:3,2nd:3,Picc:1）"
                    )
                    message.color = RED
                    page.update()
                    return

                instruments_data.append(
                    {
                        "name": name_field.value,
                        "divisions": divisions,
                        "capacities": capacities,
                    }
                )

            if not instruments_data:
                message.value = "楽器を1つ以上入力してください！"
                message.color = RED
                page.update()
                return

            existing_songs = find("songs", "event_part_id", event_part_id)

            max_order = max(
                (s.to_dict()["sort_order"] for s in existing_songs),
                default=-1,
            )

            db.collection("songs").add(
                {
                    "event_part_id": event_part_id,
                    "title": title_field.value,
                    "sort_order": max_order + 1,
                    "instruments": instruments_data,
                    "flute_difficulty": int(flute_diff_dd.value),
                    "piccolo_difficulty": int(piccolo_diff_dd.value),
                }
            )

            add_song_dialog.open = False
            page.update()

            show_event_detail(event_type)

        def cancel(e):
            add_song_dialog.open = False
            page.update()

        add_song_dialog = ft.AlertDialog(
            title=ft.Text(
                "曲を追加",
                size=20,
                weight=ft.FontWeight.BOLD,
            ),
            content=ft.Column(
                controls=[
                    title_field,
                    ft.Row(
                        [flute_diff_dd, piccolo_diff_dd],
                        spacing=10,
                    ),
                    ft.Text(
                        "パート編成（楽器ごとに分割と定員を指定）",
                        size=13,
                        weight=ft.FontWeight.BOLD,
                    ),
                    instrument_column,
                    ft.TextButton(
                        "＋ 楽器を追加",
                        on_click=add_instrument_row,
                    ),
                    message,
                ],
                tight=True,
                width=380,
                height=420,
                scroll=ft.ScrollMode.AUTO,
            ),
            actions=[
                ft.TextButton("追加する", on_click=save_song),
                ft.TextButton("キャンセル", on_click=cancel),
            ],
            actions_alignment=ft.MainAxisAlignment.CENTER,
        )

        page.show_dialog(add_song_dialog)

    # ==========================================
    # 曲の詳細画面
    # ==========================================

    def show_song_detail(song_id, event_type):

        page.clean()

        song = db.collection("songs").document(song_id).get().to_dict() or {}

        title = ft.Text(
            f"{song.get('title', '')}",
            size=26,
            weight=ft.FontWeight.BOLD,
        )

        part_controls = [
            ft.Text(
                "難易度　フルート "
                f"{song.get('flute_difficulty', DEFAULT_DIFFICULTY)} ／ "
                "ピッコロ "
                f"{song.get('piccolo_difficulty', DEFAULT_DIFFICULTY)}"
                "（5段階）",
                size=15,
                color=TEXT_SUB,
            ),
            ft.Text("パート編成", size=18, weight=ft.FontWeight.BOLD),
        ]

        for inst in song.get("instruments", []):

            detail = " / ".join(
                f"{d}（定員{c}）"
                for d, c in zip(inst["divisions"], inst["capacities"])
            )

            part_controls.append(
                ft.Text(f"・{inst['name']}：{detail}", size=15)
            )

        result_button = ft.OutlinedButton(
            "決定結果を見る",
            width=350,
            height=50,
            on_click=(lambda e: show_part_results(song_id, event_type)),
        )

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_event_detail(event_type),
        )

        action_buttons = []

        if is_admin:

            action_buttons.append(
                ft.FilledButton(
                    "パート決め（管理者）",
                    width=350,
                    height=50,
                    on_click=(lambda e: show_part_admin(song_id, event_type)),
                )
            )

        else:

            action_buttons.append(
                ft.FilledButton(
                    "パート希望を出す",
                    width=350,
                    height=50,
                    on_click=(lambda e: show_part_survey(song_id, event_type)),
                )
            )

        show_screen(
            ft.Column(
                controls=[
                    title,
                    ft.Container(
                        content=ft.Column(
                            part_controls,
                            spacing=10,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        width=350,
                        padding=14,
                        bgcolor=ft.Colors.WHITE,
                        border_radius=14,
                        border=ft.Border.all(1, LINE),
                    ),
                    *action_buttons,
                    result_button,
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # パート希望調査（ユーザー）
    # 第1〜第4希望（選択肢が少ない曲はその数まで）を choices（リスト）としてまとめて保存
    # ドキュメントIDは「曲ID_ユーザーID」
    # ==========================================

    def show_part_survey(song_id, event_type):

        page.clean()

        song = db.collection("songs").document(song_id).get().to_dict() or {}

        pref_ref = db.collection("part_preferences").document(
            f"{song_id}_{current_user_id}"
        )
        pref_doc = pref_ref.get()

        existing_choices = (
            pref_doc.to_dict().get("choices", []) if pref_doc.exists else []
        )

        options = []

        for inst in song.get("instruments", []):
            for d in inst["divisions"]:
                options.append(
                    ft.dropdown.Option(
                        key=f"{inst['name']}|{d}",
                        text=f"{inst['name']}　{d}",
                    )
                )

        options.append(ft.dropdown.Option(key="|降り", text="降り"))

        existing_map = {
            c["rank"]: f"{c['instrument']}|{c['division']}"
            for c in existing_choices
        }

        dropdowns = []

        # ★選択肢が4つより少ない曲では、希望の枠もその数に合わせる
        # （枠が4つのままだと、全部は埋められず保存できなくなる）
        rank_count = min(4, len(options))

        for rank in range(1, rank_count + 1):

            dd = ft.Dropdown(
                filled=True,
                fill_color=ft.Colors.WHITE,
                label=f"第{rank}希望",
                width=350,
                options=options,
                value=existing_map.get(rank),
            )

            dropdowns.append(dd)

        message = ft.Text("", size=14)

        def submit(e):

            values = [dd.value for dd in dropdowns]

            if any(v is None for v in values):
                message.value = "すべての希望を選択してください！"
                message.color = RED
                page.update()
                return

            if len(set(values)) != len(values):
                message.value = "同じ組み合わせを複数選ぶことはできません！"
                message.color = RED
                page.update()
                return

            choices = []

            for rank, value in enumerate(values, start=1):
                instrument, division = value.split("|")
                choices.append(
                    {
                        "rank": rank,
                        "instrument": instrument,
                        "division": division,
                    }
                )

            pref_ref.set(
                {
                    "song_id": song_id,
                    "user_id": current_user_id,
                    "choices": choices,
                }
            )

            message.value = "希望を保存しました！"
            message.color = TEXT_OK
            page.update()

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        f"{song.get('title', '')} のパート希望",
                        size=24,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "※「降り」より下に選んだパートには割り振られません",
                        size=13,
                        bgcolor=ft.Colors.WHITE,
                        color=TEXT_SUB,
                    ),
                    *dropdowns,
                    message,
                    ft.FilledButton(
                        "保存する",
                        width=350,
                        height=50,
                        on_click=submit,
                    ),
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ★名前の横の「理由を見る」で、割り振りの理由を開閉する
    # ==========================================

    def reason_row(name, reason):

        if not reason:
            return ft.Text(name, size=15)

        reason_box = ft.Container(
            content=ft.Text(reason, size=13),
            width=326,
            padding=10,
            bgcolor=PALE,
            border_radius=14,
            visible=False,
        )

        def toggle(e):
            reason_box.visible = not reason_box.visible
            button.content = (
                "理由を閉じる" if reason_box.visible else "理由を見る"
            )
            page.update()

        button = ft.TextButton("理由を見る", on_click=toggle)

        return ft.Column(
            [
                ft.Row(
                    [ft.Text(name, size=15, expand=True), button],
                    width=326,
                ),
                reason_box,
            ],
            spacing=2,
        )

    # ==========================================
    # パート決め画面（管理者）
    # 希望確認 → 自動決定 → 結果確定
    # ==========================================

    def show_part_admin(song_id, event_type):

        if not is_admin:
            show_home()
            return

        page.clean()

        song = db.collection("songs").document(song_id).get().to_dict() or {}

        pref_controls = [
            ft.Text("希望確認", size=18, weight=ft.FontWeight.BOLD)
        ]

        prefs = [d.to_dict() for d in find("part_preferences", "song_id", song_id)]

        if not prefs:
            pref_controls.append(
                ft.Text("まだ希望が提出されていません", size=14)
            )

        for p in prefs:

            name = get_user_name(p["user_id"])

            choice_text = " / ".join(
                f"第{c['rank']}希望:{c['instrument']} {c['division']}"
                for c in sorted(p.get("choices", []), key=lambda c: c["rank"])
            )

            pref_controls.append(
                ft.Text(f"・{name}：{choice_text}", size=13)
            )

        # ★新規：難易度をこの画面で変更できる（既存の曲用）
        flute_diff_dd = difficulty_dropdown(
            "フルート難易度", song.get("flute_difficulty")
        )
        piccolo_diff_dd = difficulty_dropdown(
            "ピッコロ難易度", song.get("piccolo_difficulty")
        )

        def save_difficulty(e=None):
            db.collection("songs").document(song_id).update(
                {
                    "flute_difficulty": int(flute_diff_dd.value),
                    "piccolo_difficulty": int(piccolo_diff_dd.value),
                }
            )

        def on_difficulty_change(e):
            save_difficulty()
            computed_assignment["data"] = None
            preview_column.controls.clear()
            message.value = "難易度を保存しました。自動決定をやり直してください"
            message.color = NAVY
            page.update()

        flute_diff_dd.on_select = on_difficulty_change
        piccolo_diff_dd.on_select = on_difficulty_change

        preview_column = ft.Column(spacing=5)
        message = ft.Text("", size=14)

        computed_assignment = {"data": None, "reasons": {}}

        def run_auto_assign(e):

            message.value = "計算中です…"
            message.color = TEXT_SUB
            page.update()

            assigned, reasons = auto_assign_song(song_id, event_type)
            computed_assignment["data"] = assigned
            computed_assignment["reasons"] = reasons

            preview_column.controls.clear()

            preview_column.controls.append(
                ft.Text(
                    "自動決定（プレビュー・まだ確定していません）",
                    size=16,
                    weight=ft.FontWeight.BOLD,
                )
            )

            by_slot = {}
            for uid, (instrument, division) in assigned.items():
                by_slot.setdefault((instrument, division), []).append(uid)

            # 降りは最後に表示
            ordered = sorted(by_slot.items(), key=lambda kv: kv[0][1] == "降り")

            for (instrument, division), uids in ordered:

                label = (
                    "降り" if division == "降り" else f"{instrument} {division}"
                )

                members = [
                    reason_row(get_user_name(uid), reasons.get(uid))
                    for uid in uids
                ]

                preview_column.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    f"【{label}】",
                                    size=14,
                                    weight=ft.FontWeight.BOLD,
                                ),
                                *members,
                            ],
                            spacing=2,
                        ),
                        padding=12,
                        border_radius=14,
                        border=ft.Border.all(1, LINE),
                        bgcolor=ft.Colors.WHITE,
                        width=350,
                    )
                )

            # ★定員に足りないパートを知らせる
            # （降りの希望を優先するので、空きが出ることがある）
            vacancies = []
            for inst in song.get("instruments", []):
                for d, c in zip(inst["divisions"], inst["capacities"]):
                    lack = int(c) - len(by_slot.get((inst["name"], d), []))
                    if lack > 0:
                        vacancies.append(f"{inst['name']} {d}：あと{lack}人")

            if vacancies:
                preview_column.controls.append(
                    ft.Container(
                        content=ft.Text(
                            "⚠ 定員に足りないパート\n" + "\n".join(vacancies),
                            size=14,
                            weight=ft.FontWeight.BOLD,
                            color=TEXT_WARN,
                        ),
                        width=350,
                        padding=12,
                        bgcolor="#FBECEA",
                        border_radius=14,
                    )
                )

            message.value = (
                "自動決定を計算しました。内容を確認して"
                "「結果を確定する」を押してください。"
            )
            message.color = NAVY
            page.update()

        def confirm_result(e):

            if computed_assignment["data"] is None:
                message.value = "先に「自動決定を実行」を押してください！"
                message.color = RED
                page.update()
                return

            commit_assignments(
                song_id,
                computed_assignment["data"],
                computed_assignment["reasons"],
            )

            message.value = "パートを確定しました！"
            message.color = TEXT_OK
            page.update()

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        f"{song.get('title', '')} のパート決め（管理者）",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text("難易度", size=18, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [flute_diff_dd, piccolo_diff_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    ft.Divider(),
                    ft.Container(
                        content=ft.Column(pref_controls, spacing=10),
                        width=350,
                        padding=14,
                        bgcolor=ft.Colors.WHITE,
                        border_radius=14,
                        border=ft.Border.all(1, LINE),
                    ),
                    ft.Divider(),
                    ft.FilledButton(
                        "自動決定を実行",
                        width=350,
                        height=50,
                        on_click=run_auto_assign,
                    ),
                    preview_column,
                    ft.FilledButton(
                        "結果を確定する",
                        width=350,
                        height=50,
                        on_click=confirm_result,
                    ),
                    message,
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # パート決定結果（ユーザー・管理者共通）
    # ==========================================

    def show_part_results(song_id, event_type):

        page.clean()

        song = db.collection("songs").document(song_id).get().to_dict() or {}

        results = [
            d.to_dict() for d in find("part_assignments", "song_id", song_id)
        ]

        result_controls = []

        if not results:
            result_controls.append(
                ft.Text(
                    "まだパートが確定していません",
                    size=16,
                    color=TEXT_SUB,
                )
            )
        else:

            # ★理由は、管理者には全員分、部員には自分の分だけ表示する
            # （出席率などの個人の情報が含まれるため）
            grouped = {}

            for r in results:
                grouped.setdefault(
                    part_label(r["instrument_name"], r["division"]), []
                ).append(r)

            # 降りは最後に表示
            for label, rows in sorted(
                grouped.items(), key=lambda kv: (kv[0] == "降り", kv[0])
            ):
                result_controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    label,
                                    size=16,
                                    weight=ft.FontWeight.BOLD,
                                    color=NAVY,
                                ),
                                *[
                                    reason_row(
                                        get_user_name(r["user_id"]),
                                        (
                                            r.get("reason")
                                            if is_admin
                                            or r["user_id"] == current_user_id
                                            else None
                                        ),
                                    )
                                    for r in rows
                                ],
                            ],
                            spacing=6,
                        ),
                        width=350,
                        padding=12,
                        border_radius=14,
                        border=ft.Border.all(1, LINE),
                    )
                )

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        f"{song.get('title', '')} のパート決定結果",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    *result_controls,
                    back_button,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=15,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ★新規：楽器歴の設定（本人のみ）
    # 新規登録より前に作ったアカウントもここで入力できる
    # ==========================================

    def show_instrument_years():

        set_nav(4)
        page.clean()

        user = db.collection("users").document(current_user_id).get()
        user_data = user.to_dict() if user.exists else {}

        flute_field = years_dropdown(
            "フルート歴", user_data.get("flute_years")
        )
        piccolo_field = years_dropdown(
            "ピッコロ歴", user_data.get("piccolo_years")
        )

        message = ft.Text("", size=14)

        def save(e):

            if not flute_field.value or not piccolo_field.value:
                message.value = "両方選んでください！（未経験なら「未経験」）"
                message.color = RED

            elif int(piccolo_field.value) > int(flute_field.value):
                message.value = "ピッコロ歴がフルート歴より長くなっています！"
                message.color = RED

            else:
                db.collection("users").document(current_user_id).update(
                    {
                        "flute_years": int(flute_field.value),
                        "piccolo_years": int(piccolo_field.value),
                    }
                )
                message.value = "保存しました！"
                message.color = TEXT_OK

            page.update()

        show_screen(
            ft.Column(
                controls=[
                    ft.Text(
                        "楽器歴の設定",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "※曲の難易度と合わせて、自動パート決めに使われます",
                        size=12,
                        bgcolor=ft.Colors.WHITE,
                        color=TEXT_SUB,
                    ),
                    flute_field,
                    piccolo_field,
                    ft.FilledButton(
                        "保存する",
                        width=350,
                        height=50,
                        on_click=save,
                    ),
                    message,
                    ft.OutlinedButton(
                        "メニューに戻る",
                        width=350,
                        height=50,
                        on_click=lambda e: show_menu(),
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ★メニュー画面（楽器歴・管理者の設定・ログアウト）
    # ==========================================

    def show_menu():

        set_nav(4)
        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        def item(icon, label, on_click):
            return ft.Container(
                content=ft.Row(
                    [
                        ft.Icon(icon, color=NAVY, size=24),
                        ft.Text(
                            label,
                            size=16,
                            weight=ft.FontWeight.BOLD,
                            expand=True,
                        ),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=NAVY),
                    ],
                    spacing=14,
                ),
                width=CONTENT_WIDTH,
                padding=16,
                bgcolor=ft.Colors.WHITE,
                border_radius=14,
                border=ft.Border.all(1, LINE),
                ink=True,
                on_click=on_click,
            )

        role_label = "管理者" if is_admin else "部員"

        controls = [
            ft.Text("メニュー", size=22, weight=ft.FontWeight.BOLD),
            ft.Text(f"{current_user_name} さん（{role_label}）", size=14),
            item(
                ft.Icons.MUSIC_NOTE_OUTLINED,
                "楽器歴の設定",
                lambda e: show_instrument_years(),
            ),
        ]

        if is_admin:
            controls += [
                ft.Text("管理者の設定", size=14, weight=ft.FontWeight.BOLD),
                item(
                    ft.Icons.EDIT_CALENDAR_OUTLINED,
                    "練習日を登録",
                    lambda e: show_admin(),
                ),
                item(
                    ft.Icons.KEY_OUTLINED,
                    "合言葉の設定",
                    lambda e: show_passcode_settings(),
                ),
                item(
                    ft.Icons.SETTINGS_OUTLINED,
                    "管理者管理",
                    lambda e: show_admin_management(),
                ),
            ]

        controls.append(
            item(ft.Icons.LOGOUT, "ログアウト", lambda e: show_login())
        )

        show_screen(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ホーム画面
    # ==========================================

    def show_home(year=None, month=None):

        set_nav(0)
        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        # ★新規：自分の出欠を練習IDごとにまとめて取得（カレンダーの色分け用）
        # practice_id → 出欠データ（status と、遅刻・早退なら time）
        my_attendance = {
            d.to_dict().get("practice_id"): d.to_dict()
            for d in find("attendance", "user_id", current_user_id)
        }

        def get_practices():

            # (id, date, start_time, end_time, location, content) の形で返す
            rows = []

            for doc in db.collection("practices").get():
                p = doc.to_dict()
                rows.append(
                    (
                        doc.id,
                        p.get("date", ""),
                        p.get("start_time", ""),
                        p.get("end_time", ""),
                        p.get("location", ""),
                        p.get("content", ""),
                    )
                )

            rows.sort(key=lambda r: r[1])

            return rows

        def get_attendance_counts(practice_id):

            docs = find("attendance", "practice_id", practice_id)

            total_users = len(db.collection("users").get())

            counts = {
                "出席": 0,
                "欠席": 0,
                "遅刻": 0,
                "早退": 0,
            }

            for d in docs:
                status = d.to_dict().get("status")
                if status in counts:
                    counts[status] += 1

            answered = sum(counts.values())

            counts["未回答"] = max(total_users - answered, 0)

            return counts

        def build_summary_text(counts):

            return (
                f"出席 {counts['出席']}人 / "
                f"欠席 {counts['欠席']}人 / "
                f"遅刻 {counts['遅刻']}人 / "
                f"早退 {counts['早退']}人 / "
                f"未回答 {counts['未回答']}人"
            )

        def get_attendance_groups(practice_id):

            # ★出欠ごとに名前をまとめる（遅刻・早退は時間つき、未回答の人も出す）
            answers = {
                d.to_dict()["user_id"]: d.to_dict()
                for d in find("attendance", "practice_id", practice_id)
            }

            groups = {
                "出席": [], "遅刻": [], "早退": [], "欠席": [], "未回答": []
            }

            for user_id, user in get_all_users():
                name = display_name(user)
                answer = answers.get(user_id)
                status = answer.get("status") if answer else "未回答"

                if status in ("遅刻", "早退"):
                    name += f"（{answer.get('time') or '時間未入力'}）"

                groups.setdefault(status, []).append(name)

            return groups

        def show_practice_detail(practice):

            practice_id = practice[0]
            practice_date = practice[1]
            start_time = practice[2]
            end_time = practice[3]
            location = practice[4]
            content = practice[5]

            # 出欠のドキュメントIDは「練習ID_ユーザーID」
            attendance_ref = db.collection("attendance").document(
                f"{practice_id}_{current_user_id}"
            )

            attendance_doc = attendance_ref.get()
            attendance = (
                attendance_doc.to_dict() if attendance_doc.exists else None
            )

            # ★登録できているかどうかをはっきり表示する
            attendance_message = ft.Text(
                size=15,
                weight=ft.FontWeight.BOLD,
            )

            if attendance:
                attendance_message.value = (
                    f"✅ 登録済み：{status_with_time(attendance)}"
                )
                attendance_message.color = TEXT_OK
            else:
                attendance_message.value = "⚠ まだ登録されていません"
                attendance_message.color = TEXT_WARN

            summary_message = ft.Text(
                build_summary_text(get_attendance_counts(practice_id)),
                size=14,
            )

            def close_dialog(e):
                detail_dialog.open = False
                page.update()

            def show_attendees_list(e):

                list_controls = []

                for status, names in get_attendance_groups(practice_id).items():
                    list_controls.append(
                        ft.Text(
                            f"{status}（{len(names)}人）",
                            size=15,
                            weight=ft.FontWeight.BOLD,
                        )
                    )
                    list_controls.append(
                        ft.Text("、".join(names) if names else "なし", size=14)
                    )

                def close_attendees_dialog(e):
                    attendees_dialog.open = False
                    page.update()

                attendees_dialog = ft.AlertDialog(
                    title=ft.Text(
                        "みんなの出欠",
                        size=20,
                        weight=ft.FontWeight.BOLD,
                    ),
                    content=ft.Column(
                        controls=list_controls,
                        tight=True,
                        width=300,
                        height=300,
                        scroll=ft.ScrollMode.AUTO,
                    ),
                    actions=[
                        ft.TextButton(
                            "閉じる",
                            on_click=close_attendees_dialog,
                        ),
                    ],
                    actions_alignment=ft.MainAxisAlignment.CENTER,
                )

                page.show_dialog(attendees_dialog)

            def save_status(status, time=None):

                new_attendance = {
                    "practice_id": practice_id,
                    "user_id": current_user_id,
                    "status": status,
                }

                if time:
                    new_attendance["time"] = time

                attendance_ref.set(new_attendance)

                detail_dialog.open = False
                page.update()

                # カレンダーと練習のカードを最新にする
                # （★見ていた月のまま戻る）
                show_home(current_year, current_month)

                # ★登録できたことを画面の下に表示する
                page.show_dialog(
                    ft.SnackBar(
                        ft.Text(
                            f"✅ {practice_date} を"
                            f"「{status_with_time(new_attendance)}」で登録しました",
                            color=ft.Colors.WHITE,
                        ),
                        bgcolor=TEXT_OK,
                    )
                )

            # ---- ★出欠ボタン（登録済みのものは塗りつぶしとチェックで目立たせる） ----

            status_buttons = {}

            def highlight(selected):
                for status, button in status_buttons.items():
                    on = status == selected
                    button.bgcolor = (
                        STATUS_COLORS[status] if on else ft.Colors.WHITE
                    )
                    button.content.color = (
                        STATUS_TEXT_COLORS[status] if on else TEXT_MAIN
                    )
                    button.content.value = ("✓ " if on else "") + status

            # ---- ★遅刻・早退の時間 ----

            choosing = {"status": None}

            time_dd = ft.Dropdown(
                filled=True,
                fill_color=ft.Colors.WHITE,
                width=230,
                options=[
                    ft.dropdown.Option("未定"),
                    *[
                        ft.dropdown.Option(t)
                        for t in time_choices(start_time, end_time)
                    ],
                ],
            )

            def register_with_time(e):
                if not time_dd.value:
                    attendance_message.value = (
                        "⚠ 時間を選んでください（わからなければ「未定」）"
                    )
                    attendance_message.color = RED
                    page.update()
                    return
                save_status(choosing["status"], time_dd.value)

            time_button = ft.FilledButton(
                "登録する",
                width=230, on_click=register_with_time
            )

            time_column = ft.Column(
                [time_dd, time_button], spacing=8, visible=False
            )

            def choose(status):

                if status in ("出席", "欠席"):
                    save_status(status)
                    return

                choosing["status"] = status

                saved_time = (
                    attendance.get("time")
                    if attendance and attendance.get("status") == status
                    else None
                )
                time_dd.value = saved_time
                time_dd.label = (
                    "何時に到着する？" if status == "遅刻" else "何時に帰る？"
                )
                time_button.content = f"「{status}」で登録する"
                time_column.visible = True

                attendance_message.value = (
                    f"⚠ まだ{status}は登録されていません。"
                    "時間を選んで「登録する」を押してください"
                )
                attendance_message.color = TEXT_WARN

                highlight(status)
                page.update()

            for status in ("出席", "欠席", "遅刻", "早退"):
                status_buttons[status] = ft.Container(
                    content=ft.Text(
                        status, size=16, weight=ft.FontWeight.BOLD
                    ),
                    width=110,
                    height=46,
                    border=ft.Border.all(2, STATUS_COLORS[status]),
                    border_radius=14,
                    alignment=ft.Alignment(0, 0),
                    ink=True,
                    on_click=lambda e, st=status: choose(st),
                )

            highlight(attendance.get("status") if attendance else None)

            detail_dialog = ft.AlertDialog(
                title=ft.Text(
                    "練習詳細",
                    size=22,
                    weight=ft.FontWeight.BOLD,
                ),
                content=ft.Column(
                    controls=[
                        ft.Text(f"{practice_date}", size=17),
                        ft.Text(f"{start_time} ～ {end_time}", size=17),
                        ft.Text(f"{location}", size=17),
                        ft.Divider(),
                        ft.Text(
                            "練習内容",
                            size=17,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            content if content else "（登録なし）",
                            size=16,
                        ),
                        ft.Divider(),
                        ft.Text(
                            "あなたの出欠",
                            size=17,
                            weight=ft.FontWeight.BOLD,
                        ),
                        attendance_message,
                        ft.Row(
                            list(status_buttons.values()),
                            wrap=True,
                            spacing=10,
                            run_spacing=10,
                        ),
                        time_column,
                        ft.Divider(),
                        ft.Text(
                            "出席状況",
                            size=17,
                            weight=ft.FontWeight.BOLD,
                        ),
                        summary_message,
                        ft.OutlinedButton(
                            "みんなの出欠を見る",
                            on_click=show_attendees_list,
                        ),
                    ],
                    tight=True,
                    width=320,
                    scroll=ft.ScrollMode.AUTO,
                ),
                actions=[
                    ft.TextButton(
                        content="閉じる",
                        on_click=close_dialog,
                    ),
                ],
                actions_alignment=ft.MainAxisAlignment.CENTER,
            )

            page.show_dialog(detail_dialog)

        def create_calendar(year, month):

            practices = get_practices()

            practice_dict = {}

            for practice in practices:
                practice_dict.setdefault(practice[1], []).append(practice)

            cal = calendar.Calendar(firstweekday=0)

            calendar_rows = []

            weekday_cells = []

            cell_w = 46
            cell_h = 46
            today_str = datetime.date.today().strftime("%Y/%m/%d")

            for label, color in [
                ("月", None),
                ("火", None),
                ("水", None),
                ("木", None),
                ("金", None),
                ("土", "#2F74A3"),
                ("日", RED),
            ]:
                weekday_cells.append(
                    ft.Container(
                        content=ft.Text(
                            label,
                            text_align=ft.TextAlign.CENTER,
                            color=color,
                            size=12,
                        ),
                        width=cell_w,
                    )
                )

            calendar_rows.append(
                ft.Row(
                    controls=weekday_cells,
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=0,
                )
            )

            for week in cal.monthdayscalendar(year, month):

                week_controls = []

                for day in week:

                    if day == 0:
                        week_controls.append(
                            ft.Container(width=cell_w, height=cell_h)
                        )
                        continue

                    date_string = f"{year:04d}/{month:02d}/{day:02d}"
                    day_practices = practice_dict.get(date_string, [])

                    # 練習がある日は、自分の出欠で色分けする
                    # （同じ日に2回練習があるときは、未回答の方を優先して表示）
                    bg = None
                    status = None
                    target = None
                    if day_practices:
                        target = next(
                            (
                                p
                                for p in day_practices
                                if p[0] not in my_attendance
                            ),
                            day_practices[0],
                        )
                        status = my_attendance.get(target[0], {}).get("status")
                        bg = STATUS_COLORS.get(status, STATUS_COLORS[None])

                    number_color = TEXT_MAIN
                    if day_practices and status is not None:
                        number_color = STATUS_TEXT_COLORS.get(status, TEXT_MAIN)

                    is_today = date_string == today_str

                    day_lines = [
                        ft.Text(
                            str(day),
                            size=15,
                            weight=(
                                ft.FontWeight.BOLD
                                if day_practices or is_today
                                else ft.FontWeight.NORMAL
                            ),
                            color=number_color,
                            height=20,
                        )
                    ]

                    # ★練習がある日は「出・遅・早・欠・未」の文字も出す
                    if day_practices:
                        day_lines.append(
                            ft.Text(
                                STATUS_MARKS.get(status, ""),
                                size=11,
                                weight=ft.FontWeight.BOLD,
                                color=STATUS_TEXT_COLORS.get(status, TEXT_MAIN),
                                height=15,
                            )
                        )

                    # ★未回答の日は赤い枠だけにして、登録済みと区別する
                    circle = ft.Container(
                        content=ft.Column(
                            day_lines,
                            spacing=0,
                            alignment=ft.MainAxisAlignment.CENTER,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        width=cell_w - 6,
                        height=cell_h - 6,
                        bgcolor=bg,
                        border_radius=cell_w,
                        border=(
                            ft.Border.all(2, TEXT_WARN)
                            if day_practices and status is None
                            else None
                        ),
                        alignment=ft.Alignment(0, 0),
                    )

                    # 今日は紺の四角の枠で囲む
                    week_controls.append(
                        ft.Container(
                            content=circle,
                            width=cell_w,
                            height=cell_h,
                            border_radius=14,
                            border=(
                                ft.Border.all(2, NAVY)
                                if is_today
                                else None
                            ),
                            alignment=ft.Alignment(0, 0),
                            on_click=(
                                (lambda e, p=target:
                                    show_practice_detail(p))
                                if day_practices
                                else None
                            ),
                        )
                    )

                calendar_rows.append(
                    ft.Row(
                        controls=week_controls,
                        alignment=ft.MainAxisAlignment.CENTER,
                        spacing=0,
                    )
                )

            return ft.Column(
                controls=calendar_rows,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=3,
            )

        today = datetime.date.today()

        current_year = year or today.year
        current_month = month or today.month

        def update_calendar():

            calendar_title.value = f"{current_month}月"

            calendar_year.value = str(current_year)

            calendar_container.content = create_calendar(
                current_year,
                current_month,
            )

            practice_list.controls = build_practice_cards()

            page.update()

        def previous_month(e):

            nonlocal current_year, current_month

            current_month -= 1

            if current_month == 0:
                current_month = 12
                current_year -= 1

            update_calendar()

        def next_month(e):

            nonlocal current_year, current_month

            current_month += 1

            if current_month == 13:
                current_month = 1
                current_year += 1

            update_calendar()

        calendar_title = ft.Text(
            f"{current_month}月",
            size=26,
            weight=ft.FontWeight.BOLD,
            color=NAVY,
        )
        calendar_year = ft.Text(str(current_year), size=14, color=TEXT_SUB)

        calendar_container = ft.Container(
            content=create_calendar(current_year, current_month),
        )

        legend = ft.Row(
            controls=[
                ft.Row(
                    [
                        ft.Container(
                            width=12,
                            height=12,
                            border_radius=6,
                            bgcolor=STATUS_COLORS[key],
                            border=(
                                ft.Border.all(2, TEXT_WARN)
                                if key is None
                                else None
                            ),
                        ),
                        ft.Text(text, size=12),
                    ],
                    spacing=3,
                )
                for key, text in [
                    (None, "未回答"),
                    ("出席", "出席"),
                    ("遅刻", "遅刻"),
                    ("早退", "早退"),
                    ("欠席", "欠席"),
                ]
            ],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=10,
        )

        # ---- ★カレンダーの下に並べる練習のカード ----

        today_str = today.strftime("%Y/%m/%d")
        all_practices = get_practices()
        upcoming = [p for p in all_practices if p[1] >= today_str]
        next_id = upcoming[0][0] if upcoming else None
        unanswered = [p for p in upcoming if p[0] not in my_attendance]

        def practice_card(practice):

            attendance = my_attendance.get(practice[0])
            date = datetime.datetime.strptime(practice[1], "%Y/%m/%d")

            title_row = [
                ft.Text(
                    f"{date.month}/{date.day}（{WEEKDAYS[date.weekday()]}）",
                    size=16,
                    weight=ft.FontWeight.BOLD,
                    color=NAVY,
                ),
            ]

            if practice[0] == next_id:
                title_row.append(
                    ft.Container(
                        content=ft.Text(
                            "次の練習",
                            size=11,
                            color=ft.Colors.WHITE,
                            weight=ft.FontWeight.BOLD,
                        ),
                        bgcolor=RED,
                        border_radius=4,
                        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    )
                )

            return ft.Container(
                content=ft.Row(
                    [
                        # 左：時間
                        ft.Container(
                            content=ft.Column(
                                [
                                    ft.Text(
                                        time,
                                        size=14,
                                        color=ft.Colors.WHITE,
                                        weight=ft.FontWeight.BOLD,
                                    )
                                    for time in (practice[2], practice[3])
                                ],
                                spacing=12,
                                alignment=ft.MainAxisAlignment.CENTER,
                                horizontal_alignment=(
                                    ft.CrossAxisAlignment.CENTER
                                ),
                            ),
                            width=68,
                            height=92,
                            bgcolor=NAVY,
                            border_radius=ft.BorderRadius.only(
                                top_left=13, bottom_left=13
                            ),
                            alignment=ft.Alignment(0, 0),
                        ),
                        # 右：日付・場所・自分の出欠
                        ft.Column(
                            [
                                ft.Row(title_row, spacing=8),
                                ft.Text(
                                    "　".join(
                                        t
                                        for t in (practice[4], practice[5])
                                        if t
                                    ),
                                    size=13,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                ft.Text(
                                    (
                                        "✅ " + status_with_time(attendance)
                                        if attendance
                                        else "⚠ 未回答（タップで登録）"
                                    ),
                                    size=13,
                                    weight=ft.FontWeight.BOLD,
                                    color=TEXT_OK if attendance else TEXT_WARN,
                                ),
                            ],
                            spacing=4,
                            expand=True,
                            alignment=ft.MainAxisAlignment.CENTER,
                        ),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, color=NAVY),
                    ],
                    spacing=12,
                ),
                width=CONTENT_WIDTH,
                height=94,
                bgcolor=ft.Colors.WHITE,
                border_radius=14,
                border=ft.Border.all(1, LINE),
                ink=True,
                on_click=lambda e: show_practice_detail(practice),
            )

        def build_practice_cards():

            prefix = f"{current_year:04d}/{current_month:02d}/"
            rows = [p for p in all_practices if p[1].startswith(prefix)]

            # 今月は、終わった練習を省いて今日からの分だけ並べる
            if (current_year, current_month) == (today.year, today.month):
                rows = [p for p in rows if p[1] >= today_str]

            if not rows:
                return [ft.Text("この月の予定はありません", size=14)]

            return [practice_card(p) for p in rows]

        practice_list = ft.Column(build_practice_cards(), spacing=10)

        # ---- ヘッダー（未回答があるとベルに赤い丸がつく） ----

        def open_unanswered(e):
            if unanswered:
                show_practice_detail(unanswered[0])

        bell = ft.Stack(
            [
                ft.IconButton(
                    icon=ft.Icons.NOTIFICATIONS_OUTLINED,
                    icon_color=NAVY,
                    on_click=open_unanswered,
                ),
                ft.Container(
                    width=10,
                    height=10,
                    border_radius=5,
                    bgcolor=RED,
                    right=9,
                    top=8,
                    visible=bool(unanswered),
                ),
            ],
            width=44,
            height=44,
        )

        header = ft.Row(
            controls=[
                ft.Column(
                    [
                        ft.Text(
                            "BandMatch",
                            size=20,
                            weight=ft.FontWeight.BOLD,
                            color=NAVY,
                        ),
                        ft.Text(
                            f"{current_user_name} さん",
                            size=13,
                            color=TEXT_SUB,
                        ),
                    ],
                    spacing=0,
                ),
                bell,
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            width=CONTENT_WIDTH,
        )

        unanswered_banner = ft.Container(
            content=ft.Text(
                f"⚠ 未回答の練習が{len(unanswered)}件あります（タップで回答）",
                size=14,
                weight=ft.FontWeight.BOLD,
                color=TEXT_WARN,
            ),
            width=CONTENT_WIDTH,
            padding=10,
            bgcolor="#FBECEA",
            border_radius=14,
            visible=bool(unanswered),
            on_click=open_unanswered,
        )

        calendar_section = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Row(
                                [calendar_title, calendar_year], spacing=8
                            ),
                            ft.Row(
                                [
                                    ft.IconButton(
                                        icon=ft.Icons.ARROW_BACK,
                                        icon_color=NAVY,
                                        on_click=previous_month,
                                    ),
                                    ft.IconButton(
                                        icon=ft.Icons.ARROW_FORWARD,
                                        icon_color=NAVY,
                                        on_click=next_month,
                                    ),
                                ],
                                spacing=4,
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    calendar_container,
                    legend,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=4,
            ),
            width=CONTENT_WIDTH,
            padding=ft.Padding.only(left=12, right=6, top=6, bottom=12),
            bgcolor=ft.Colors.WHITE,
            border_radius=18,
            border=ft.Border.all(1, LINE),
        )

        show_screen(
            ft.Column(
                controls=[
                    header,
                    unanswered_banner,
                    calendar_section,
                    practice_list,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 最初はログイン画面
    # ==========================================

    show_login()


# ==========================================
# アプリ起動（ブラウザで開く）
# ==========================================

if __name__ == "__main__":
    # Cloud Run では PORT が自動で設定されるので、
    # 外からのアクセスを受けられるよう 0.0.0.0 で待ち受ける
    on_cloud = "PORT" in os.environ

    ft.run(
        main,
        assets_dir="assets",
        view=ft.AppView.WEB_BROWSER,
        host="0.0.0.0" if on_cloud else None,
        port=int(os.environ.get("PORT", 8550)),
    )
