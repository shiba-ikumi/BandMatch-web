import flet as ft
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

# カレンダーの色（自分の出欠）。None は未回答
STATUS_COLORS = {
    None: "#FFE0B2",
    "出席": "#C8E6C9",
    "遅刻": "#FFF59D",
    "早退": "#FFF59D",
    "欠席": "#FFCDD2",
}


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
    detail_map = {}  # 管理者プレビュー用の内訳

    for user_id in user_ids:

        user_doc = db.collection("users").document(user_id).get()
        user_data = user_doc.to_dict() if user_doc.exists else {}

        grade_score = GRADE_WEIGHT.get(user_data.get("grade", ""), 0) / 4
        attendance_rate = calculate_attendance_rate(user_id)

        camp_ok = get_camp_attendance(camp_type, user_id)
        camp_ok_map[user_id] = camp_ok

        for choice in user_prefs[user_id]:

            rank = choice["rank"]
            instrument = choice["instrument"]
            division = choice["division"]

            if division == "降り":
                continue

            piccolo = is_piccolo_part(instrument, division)
            difficulty = part_difficulty(song, instrument, division)
            fit = experience_fit(user_data, piccolo, difficulty)

            if difficulty >= HARD_DIFFICULTY and fit < MIN_FIT_FOR_HARD:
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
                "fit": fit,
                "difficulty": difficulty,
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

    details = {
        uid: detail_map.get((uid, key))
        for uid, key in assigned.items()
    }

    return assigned, details


# ==========================================
# 割り振り結果を確定保存
# ドキュメントIDは「曲ID_ユーザーID」
# ==========================================

def commit_assignments(song_id, assigned):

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
    page.bgcolor = "#FFFFE0"
    page.horizontal_alignment = ft.CrossAxisAlignment.CENTER
    page.vertical_alignment = ft.MainAxisAlignment.CENTER

    # ==========================================
    # 現在ログインしているユーザー（セッション）
    # ==========================================

    current_user_id = None
    current_user_name = ""
    is_admin = False

    # ★新規：難易度を選ぶドロップダウン（曲追加・パート決めで共通）
    def difficulty_dropdown(label, value, width=175):
        return ft.Dropdown(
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

        page.clean()

        title = ft.Text(
            "🎺 BandMatch",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        email = ft.TextField(
            label="メールアドレス",
            width=350,
        )

        password = ft.TextField(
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
                message.color = ft.Colors.RED

            elif email.value == "":
                message.value = "メールアドレスを入力してください！"
                message.color = ft.Colors.RED

            elif password.value == "":
                message.value = "パスワードを入力してください！"
                message.color = ft.Colors.RED

            else:

                docs = (
                    db.collection("users")
                    .where(filter=eq("email", email.value))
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
                    message.color = ft.Colors.RED

            page.update()

        login_button = ft.ElevatedButton(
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

        page.add(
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

        page.clean()

        title = ft.Text(
            "🎺 BandMatch",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        signup_text = ft.Text(
            "アカウント新規作成",
            size=24,
        )

        grade_dropdown = ft.Dropdown(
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
            label="氏名",
            hint_text="山田 太郎",
            width=350,
        )

        nickname_field = ft.TextField(
            label="あだ名",
            hint_text="たろちゃん",
            width=350,
        )

        # ★新規：フルート歴・ピッコロ歴（年数）
        # （入力ではなく、0〜30年から選ぶ方式）
        flute_years_field = years_dropdown("フルート歴", None)
        piccolo_years_field = years_dropdown("ピッコロ歴", None)

        signup_email = ft.TextField(
            label="メールアドレス",
            width=350,
        )

        signup_password = ft.TextField(
            label="パスワード",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        signup_password_confirm = ft.TextField(
            label="パスワード（確認）",
            password=True,
            can_reveal_password=True,
            width=350,
        )

        # ★新規：サークルの合言葉
        passcode_field = ft.TextField(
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

            if grade_dropdown.value is None:
                signup_message.value = "学年を選択してください！"
                signup_message.color = ft.Colors.RED

            elif name_field.value == "":
                signup_message.value = "氏名を入力してください！"
                signup_message.color = ft.Colors.RED

            elif nickname_field.value == "":
                signup_message.value = "あだ名を入力してください！"
                signup_message.color = ft.Colors.RED

            elif (flute_years_field.value or "") == "":
                signup_message.value = "フルート歴を選んでください！"
                signup_message.color = ft.Colors.RED

            elif (piccolo_years_field.value or "") == "":
                signup_message.value = (
                    "ピッコロ歴を選んでください！（未経験なら「未経験」）"
                )
                signup_message.color = ft.Colors.RED

            elif int(piccolo_years_field.value) > int(flute_years_field.value):
                signup_message.value = (
                    "ピッコロ歴がフルート歴より長くなっています！"
                )
                signup_message.color = ft.Colors.RED

            elif signup_email.value == "":
                signup_message.value = "メールアドレスを入力してください！"
                signup_message.color = ft.Colors.RED

            elif signup_password.value == "":
                signup_message.value = "パスワードを入力してください！"
                signup_message.color = ft.Colors.RED

            elif signup_password_confirm.value == "":
                signup_message.value = (
                    "パスワード（確認）を入力してください！"
                )
                signup_message.color = ft.Colors.RED

            elif signup_password.value != signup_password_confirm.value:
                signup_message.value = "パスワードが一致しません！"
                signup_message.color = ft.Colors.RED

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
                    signup_message.color = ft.Colors.RED

                elif not is_first_user and entered_passcode != club_passcode:

                    signup_message.value = "合言葉が違います！"
                    signup_message.color = ft.Colors.RED

                elif already:

                    signup_message.value = (
                        "このメールアドレスは既に登録されています！"
                    )
                    signup_message.color = ft.Colors.RED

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

                    signup_message.color = ft.Colors.GREEN

            page.update()

        create_button = ft.ElevatedButton(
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

        page.add(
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

        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        admin_title = ft.Text(
            "🎺 BandMatch",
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
            label="年",
            width=110,
            value=str(today.year),
            options=num_options(range(today.year, today.year + 2)),
        )

        month_dd = ft.Dropdown(
            label="月",
            width=105,
            value=str(today.month),
            options=num_options(range(1, 13)),
        )

        day_dd = ft.Dropdown(
            label="日",
            width=105,
            value=str(today.day),
        )

        weekday_text = ft.Text("", size=14, color=ft.Colors.GREY_800)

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
            label="開始時間",
            width=170,
            value="18:00",
            options=time_options,
        )

        end_dd = ft.Dropdown(
            label="終了時間",
            width=170,
            value="21:00",
            options=time_options,
        )

        # 場所：登録済みの場所から選ぶ ＋ 新しく追加できる
        location_dd = ft.Dropdown(label="場所", width=350)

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
            label="新しい場所",
            hint_text="例：900番講堂",
            width=240,
        )

        def add_location(e):
            name = (new_location_field.value or "").strip()
            if name == "":
                message.value = "追加する場所の名前を入力してください！"
                message.color = ft.Colors.RED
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
                message.color = ft.Colors.GREEN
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
                message.color = ft.Colors.RED

            elif location_dd.value is None:
                message.value = "場所を選んでください！"
                message.color = ft.Colors.RED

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
                    f"（{location_dd.value}）を登録しました！🎺"
                )
                message.color = ft.Colors.GREEN

            page.update()

        register_button = ft.ElevatedButton(
            "練習日を登録",
            width=350,
            height=50,
            on_click=register_practice,
        )

        back_button = ft.OutlinedButton(
            "ホームに戻る",
            width=350,
            height=50,
            on_click=lambda e: show_home(),
        )

        page.add(
            ft.Column(
                controls=[
                    admin_title,
                    admin_text,
                    ft.Text("📅 練習日", size=16, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [year_dd, month_dd, day_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    weekday_text,
                    ft.Text("⏰ 時間", size=16, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [start_dd, end_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    ft.Text("📍 場所", size=16, weight=ft.FontWeight.BOLD),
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

        page.clean()

        controls = [
            ft.Text(
                "🏕 合宿の出欠設定",
                size=22,
                weight=ft.FontWeight.BOLD,
            ),
            ft.Text(
                "※来られる合宿はONにしてください。"
                "自動パート決めの際に考慮されます",
                size=12,
                color=ft.Colors.GREY,
            ),
        ]

        switches = {}

        for camp_type in ["spring", "summer"]:

            sw = ft.Switch(
                label=f"{CAMP_LABELS[camp_type]}　（来るならON）",
                value=get_camp_attendance(camp_type, current_user_id),
            )

            switches[camp_type] = sw
            controls.append(sw)

        message = ft.Text("", size=14)

        def save(e):

            for camp_type, sw in switches.items():

                db.collection("camp_attendance").document(
                    f"{camp_type}_{current_user_id}"
                ).set(
                    {
                        "camp_type": camp_type,
                        "user_id": current_user_id,
                        "attending": bool(sw.value),
                    }
                )

            message.value = "保存しました！"
            message.color = ft.Colors.GREEN
            page.update()

        controls.append(
            ft.ElevatedButton(
                "保存する",
                width=350,
                height=50,
                on_click=save,
            )
        )

        controls.append(message)

        controls.append(
            ft.OutlinedButton(
                "ホームに戻る",
                width=350,
                height=50,
                on_click=lambda e: show_home(),
            )
        )

        page.add(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # 合宿に誰が来るか一覧（管理者・閲覧のみ）
    # ==========================================

    def show_camp_admin_view():

        if not is_admin:
            show_home()
            return

        page.clean()

        users = get_all_users()

        existing_map = {}

        for doc in db.collection("camp_attendance").get():
            c = doc.to_dict()
            existing_map[(c["camp_type"], c["user_id"])] = c["attending"]

        controls = [
            ft.Text(
                "🏕 合宿に誰が来るか（管理者）",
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

            attending_names = []
            not_attending_names = []

            for user_id, user in users:

                name = display_name(user)

                if existing_map.get((camp_type, user_id), False):
                    attending_names.append(name)
                else:
                    not_attending_names.append(name)

            controls.append(
                ft.Text(
                    "来る："
                    + (
                        "、".join(attending_names)
                        if attending_names
                        else "（まだいません）"
                    ),
                    size=14,
                )
            )

            controls.append(
                ft.Text(
                    "来ない／未設定："
                    + (
                        "、".join(not_attending_names)
                        if not_attending_names
                        else "（なし）"
                    ),
                    size=14,
                    color=ft.Colors.GREY,
                )
            )

        controls.append(
            ft.OutlinedButton(
                "ホームに戻る",
                width=350,
                height=50,
                on_click=lambda e: show_home(),
            )
        )

        page.add(
            ft.Column(
                controls=controls,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=10,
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

        page.clean()

        users = get_all_users()

        controls = [
            ft.Text(
                "⚙ 管理者管理",
                size=22,
                weight=ft.FontWeight.BOLD,
            ),
            ft.Text(
                "※代替わりの際は、新しい執行代をONにしてください",
                size=12,
                color=ft.Colors.GREY,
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
                message.color = ft.Colors.RED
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
            message.color = ft.Colors.GREEN
            page.update()

        controls.append(
            ft.ElevatedButton(
                "保存する",
                width=350,
                height=50,
                on_click=save,
            )
        )

        controls.append(message)

        controls.append(
            ft.OutlinedButton(
                "ホームに戻る",
                width=350,
                height=50,
                on_click=lambda e: show_home(),
            )
        )

        page.add(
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

        page.clean()

        current = get_club_passcode()

        current_text = ft.Text(
            f"現在の合言葉：{current}" if current else "現在の合言葉：（未設定）",
            size=16,
        )

        new_field = ft.TextField(
            label="新しい合言葉",
            hint_text="4文字以上",
            width=350,
        )

        message = ft.Text("", size=14)

        def save(e):

            value = (new_field.value or "").strip()

            if len(value) < 4:
                message.value = "合言葉は4文字以上にしてください！"
                message.color = ft.Colors.RED

            else:
                db.collection("settings").document("club").set(
                    {"passcode": value}
                )

                current_text.value = f"現在の合言葉：{value}"
                new_field.value = ""

                message.value = "合言葉を保存しました！"
                message.color = ft.Colors.GREEN

            page.update()

        page.add(
            ft.Column(
                controls=[
                    ft.Text(
                        "🔑 合言葉の設定",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "※新規登録のときに必要になります。部員にだけ伝えてください。\n"
                        "※変更しても、登録済みの部員はそのままログインできます",
                        size=12,
                        color=ft.Colors.GREY,
                    ),
                    current_text,
                    new_field,
                    ft.ElevatedButton(
                        "保存する",
                        width=350,
                        height=50,
                        on_click=save,
                    ),
                    message,
                    ft.OutlinedButton(
                        "ホームに戻る",
                        width=350,
                        height=50,
                        on_click=lambda e: show_home(),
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

        page.clean()

        title = ft.Text(
            "🎪 イベント",
            size=32,
            weight=ft.FontWeight.BOLD,
        )

        buttons = []

        for ev_type, ev_name in EVENT_TYPE_LABELS.items():

            buttons.append(
                ft.ElevatedButton(
                    f"🎪 {ev_name} ▶",
                    width=350,
                    height=50,
                    on_click=(lambda e, t=ev_type: show_event_detail(t)),
                )
            )

        back_button = ft.OutlinedButton(
            "ホームに戻る",
            width=350,
            height=50,
            on_click=lambda e: show_home(),
        )

        page.add(
            ft.Column(
                controls=[title, *buttons, back_button],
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
                        color=ft.Colors.GREY,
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
            f"🎪 {event_name}",
            size=28,
            weight=ft.FontWeight.BOLD,
        )

        back_button = ft.OutlinedButton(
            "イベント一覧に戻る",
            width=350,
            height=50,
            on_click=lambda e: show_events(),
        )

        page.add(
            ft.Column(
                controls=[title, *section_controls, back_button],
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
                label="楽器名",
                hint_text="Flute",
                width=160,
            )

            divisions_field = ft.TextField(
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
                message.color = ft.Colors.RED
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
                    message.color = ft.Colors.RED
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
                message.color = ft.Colors.RED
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
                "🎵 曲を追加",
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
            f"🎵 {song.get('title', '')}",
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
                color=ft.Colors.GREY_800,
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
            "📊 決定結果を見る",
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
                ft.ElevatedButton(
                    "⚙ パート決め（管理者）",
                    width=350,
                    height=50,
                    on_click=(lambda e: show_part_admin(song_id, event_type)),
                )
            )

        else:

            action_buttons.append(
                ft.ElevatedButton(
                    "🗳 パート希望を出す",
                    width=350,
                    height=50,
                    on_click=(lambda e: show_part_survey(song_id, event_type)),
                )
            )

        page.add(
            ft.Column(
                controls=[
                    title,
                    *part_controls,
                    ft.Divider(),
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
    # 第1〜第4希望を choices（リスト）としてまとめて保存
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

        for rank in range(1, 5):

            dd = ft.Dropdown(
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
                message.color = ft.Colors.RED
                page.update()
                return

            if len(set(values)) != len(values):
                message.value = "同じ組み合わせを複数選ぶことはできません！"
                message.color = ft.Colors.RED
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

            message.value = "希望を保存しました！🎺"
            message.color = ft.Colors.GREEN
            page.update()

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        page.add(
            ft.Column(
                controls=[
                    ft.Text(
                        f"🗳 {song.get('title', '')} のパート希望",
                        size=24,
                        weight=ft.FontWeight.BOLD,
                    ),
                    *dropdowns,
                    message,
                    ft.ElevatedButton(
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
            ft.Text("📋 希望確認", size=18, weight=ft.FontWeight.BOLD)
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
            message.color = ft.Colors.BLUE
            page.update()

        flute_diff_dd.on_select = on_difficulty_change
        piccolo_diff_dd.on_select = on_difficulty_change

        preview_column = ft.Column(spacing=5)
        message = ft.Text("", size=14)

        computed_assignment = {"data": None}

        def run_auto_assign(e):

            message.value = "計算中です…"
            message.color = ft.Colors.GREY
            page.update()

            assigned, details = auto_assign_song(song_id, event_type)
            computed_assignment["data"] = assigned

            preview_column.controls.clear()

            preview_column.controls.append(
                ft.Text(
                    "🤖 自動決定（プレビュー・まだ確定していません）",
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

                lines = []
                for uid in uids:
                    d = details.get(uid)
                    if d:
                        lines.append(
                            f"{get_user_name(uid)}"
                            f"（第{d['rank']}希望・出席{d['attendance']:.0%}"
                            f"・経験{d['fit']:.0%}）"
                        )
                    else:
                        lines.append(get_user_name(uid))

                preview_column.controls.append(
                    ft.Container(
                        content=ft.Column(
                            [
                                ft.Text(
                                    f"【{label}】",
                                    size=14,
                                    weight=ft.FontWeight.BOLD,
                                ),
                                *[ft.Text(l, size=13) for l in lines],
                            ],
                            spacing=2,
                        ),
                        padding=8,
                        border_radius=8,
                        bgcolor=ft.Colors.WHITE,
                        width=350,
                    )
                )

            message.value = (
                "自動決定を計算しました。内容を確認して"
                "「結果を確定する」を押してください。"
            )
            message.color = ft.Colors.BLUE
            page.update()

        def confirm_result(e):

            if computed_assignment["data"] is None:
                message.value = "先に「🤖 自動決定を実行」を押してください！"
                message.color = ft.Colors.RED
                page.update()
                return

            commit_assignments(song_id, computed_assignment["data"])

            message.value = "パートを確定しました！🎺"
            message.color = ft.Colors.GREEN
            page.update()

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        page.add(
            ft.Column(
                controls=[
                    ft.Text(
                        f"⚙ {song.get('title', '')} のパート決め（管理者）",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text("🎚 難易度", size=18, weight=ft.FontWeight.BOLD),
                    ft.Row(
                        [flute_diff_dd, piccolo_diff_dd],
                        spacing=10,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                    ft.Divider(),
                    *pref_controls,
                    ft.Divider(),
                    ft.ElevatedButton(
                        "🤖 自動決定を実行",
                        width=350,
                        height=50,
                        on_click=run_auto_assign,
                    ),
                    preview_column,
                    ft.ElevatedButton(
                        "✅ 結果を確定する",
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
                    color=ft.Colors.GREY,
                )
            )
        else:

            grouped = {}

            for r in results:
                name = get_user_name(r["user_id"])
                label = (
                    "降り"
                    if r["division"] == "降り"
                    else f"{r['instrument_name']} {r['division']}"
                )
                grouped.setdefault(label, []).append(name)

            for label, names in grouped.items():
                result_controls.append(
                    ft.Text(f"【{label}】{', '.join(names)}", size=15)
                )

        back_button = ft.OutlinedButton(
            "戻る",
            width=350,
            height=50,
            on_click=lambda e: show_song_detail(song_id, event_type),
        )

        page.add(
            ft.Column(
                controls=[
                    ft.Text(
                        f"📊 {song.get('title', '')} のパート決定結果",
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
                message.color = ft.Colors.RED

            elif int(piccolo_field.value) > int(flute_field.value):
                message.value = "ピッコロ歴がフルート歴より長くなっています！"
                message.color = ft.Colors.RED

            else:
                db.collection("users").document(current_user_id).update(
                    {
                        "flute_years": int(flute_field.value),
                        "piccolo_years": int(piccolo_field.value),
                    }
                )
                message.value = "保存しました！"
                message.color = ft.Colors.GREEN

            page.update()

        page.add(
            ft.Column(
                controls=[
                    ft.Text(
                        "🎶 楽器歴の設定",
                        size=22,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(
                        "※曲の難易度と合わせて、自動パート決めに使われます",
                        size=12,
                        color=ft.Colors.GREY,
                    ),
                    flute_field,
                    piccolo_field,
                    ft.ElevatedButton(
                        "保存する",
                        width=350,
                        height=50,
                        on_click=save,
                    ),
                    message,
                    ft.OutlinedButton(
                        "ホームに戻る",
                        width=350,
                        height=50,
                        on_click=lambda e: show_home(),
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            )
        )

    # ==========================================
    # ホーム画面
    # ==========================================

    def show_home():

        page.clean()
        page.vertical_alignment = ft.MainAxisAlignment.START

        # ★新規：自分の出欠を練習IDごとにまとめて取得（カレンダーの色分け用）
        my_status = {
            d.to_dict().get("practice_id"): d.to_dict().get("status")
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

        def get_attendance_list(practice_id):

            display_rows = []

            for d in find("attendance", "practice_id", practice_id):
                a = d.to_dict()
                display_rows.append((get_user_name(a["user_id"]), a["status"]))

            display_rows.sort(key=lambda r: r[1])

            return display_rows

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

            attendance = attendance_ref.get()

            if attendance.exists:
                current_status = (
                    f"現在の出欠：{attendance.to_dict()['status']}"
                )
            else:
                current_status = "現在の出欠：未回答"

            attendance_message = ft.Text(
                current_status,
                size=15,
            )

            summary_message = ft.Text(
                build_summary_text(get_attendance_counts(practice_id)),
                size=14,
            )

            def close_dialog(e):
                detail_dialog.open = False
                page.update()

            def show_attendees_list(e):

                attendee_rows = get_attendance_list(practice_id)

                if attendee_rows:

                    list_controls = [
                        ft.Text(
                            f"{status}：{name}",
                            size=14,
                        )
                        for name, status in attendee_rows
                    ]

                else:

                    list_controls = [
                        ft.Text(
                            "まだ出欠登録がありません",
                            size=14,
                        )
                    ]

                def close_attendees_dialog(e):
                    attendees_dialog.open = False
                    page.update()

                attendees_dialog = ft.AlertDialog(
                    title=ft.Text(
                        "👥 出席者一覧",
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

            def save_status(status):

                attendance_ref.set(
                    {
                        "practice_id": practice_id,
                        "user_id": current_user_id,
                        "status": status,
                    }
                )

                attendance_message.value = f"出欠を「{status}」にしました！"
                attendance_message.color = ft.Colors.GREEN

                summary_message.value = build_summary_text(
                    get_attendance_counts(practice_id)
                )

                detail_dialog.open = False

                page.update()

                # カレンダーの色と「次の練習」を最新にする
                show_home()

            detail_dialog = ft.AlertDialog(
                title=ft.Text(
                    "🎵 練習詳細",
                    size=22,
                    weight=ft.FontWeight.BOLD,
                ),
                content=ft.Column(
                    controls=[
                        ft.Text(f"📅 {practice_date}", size=17),
                        ft.Text(f"⏰ {start_time} ～ {end_time}", size=17),
                        ft.Text(f"📍 {location}", size=17),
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
                            "👤 あなたの出欠",
                            size=17,
                            weight=ft.FontWeight.BOLD,
                        ),
                        attendance_message,
                        ft.Divider(),
                        ft.Text(
                            "👥 出席状況",
                            size=17,
                            weight=ft.FontWeight.BOLD,
                        ),
                        summary_message,
                        ft.OutlinedButton(
                            "出席者を見る",
                            on_click=show_attendees_list,
                        ),
                    ],
                    tight=True,
                    width=320,
                    scroll=ft.ScrollMode.AUTO,
                ),
                actions=[
                    ft.TextButton(
                        content="🟢 出席",
                        on_click=lambda e: save_status("出席"),
                    ),
                    ft.TextButton(
                        content="🔴 欠席",
                        on_click=lambda e: save_status("欠席"),
                    ),
                    ft.TextButton(
                        content="🟡 遅刻",
                        on_click=lambda e: save_status("遅刻"),
                    ),
                    ft.TextButton(
                        content="🔵 早退",
                        on_click=lambda e: save_status("早退"),
                    ),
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
                ("土", ft.Colors.BLUE),
                ("日", ft.Colors.RED),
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
                    bg = None
                    if day_practices:
                        status = my_status.get(day_practices[0][0])
                        bg = STATUS_COLORS.get(status, STATUS_COLORS[None])

                    is_today = date_string == today_str

                    week_controls.append(
                        ft.Container(
                            content=ft.Text(
                                str(day),
                                size=15,
                                weight=(
                                    ft.FontWeight.BOLD
                                    if day_practices or is_today
                                    else ft.FontWeight.NORMAL
                                ),
                                text_align=ft.TextAlign.CENTER,
                            ),
                            width=cell_w - 4,
                            height=cell_h - 4,
                            margin=2,
                            bgcolor=bg,
                            border_radius=cell_w,
                            border=(
                                ft.Border.all(2, ft.Colors.BLUE)
                                if is_today
                                else None
                            ),
                            alignment=ft.Alignment(0, 0),
                            on_click=(
                                (lambda e, p=day_practices[0]:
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

        current_year = today.year
        current_month = today.month

        def update_calendar():

            calendar_title.value = f"{current_year}年{current_month}月"

            calendar_container.content = create_calendar(
                current_year,
                current_month,
            )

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
            f"{current_year}年{current_month}月",
            size=18,
            weight=ft.FontWeight.BOLD,
        )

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
                        ),
                        ft.Text(text, size=11),
                    ],
                    spacing=3,
                )
                for key, text in [
                    (None, "未回答"),
                    ("出席", "出席"),
                    ("遅刻", "遅刻/早退"),
                    ("欠席", "欠席"),
                ]
            ],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=10,
        )

        # ---- 次の練習カード ----

        today_str = today.strftime("%Y/%m/%d")
        upcoming = [p for p in get_practices() if p[1] >= today_str]

        if upcoming:
            nxt = upcoming[0]
            nxt_status = my_status.get(nxt[0], "未回答")
            next_card_body = ft.Column(
                [
                    ft.Text("次の練習", size=12, color=ft.Colors.GREY_700),
                    ft.Text(
                        f"{nxt[1]}　{nxt[2]}〜{nxt[3]}",
                        size=17,
                        weight=ft.FontWeight.BOLD,
                    ),
                    ft.Text(f"📍 {nxt[4]}", size=13),
                    ft.Text(
                        f"あなたの出欠：{nxt_status}　（タップで回答）",
                        size=13,
                        color=(
                            ft.Colors.ORANGE_800
                            if nxt_status == "未回答"
                            else ft.Colors.GREEN_800
                        ),
                    ),
                ],
                spacing=2,
            )
            next_on_click = lambda e, p=nxt: show_practice_detail(p)
        else:
            next_card_body = ft.Text(
                "予定されている練習はまだありません", size=14
            )
            next_on_click = None

        next_card = ft.Container(
            content=next_card_body,
            padding=14,
            width=CONTENT_WIDTH,
            bgcolor=ft.Colors.WHITE,
            border_radius=14,
            border=ft.Border.all(1, "#E0E0E0"),
            on_click=next_on_click,
        )

        # ---- メニュー（2列のタイル） ----

        def tile(icon, label, on_click, highlight=False):
            return ft.Container(
                content=ft.Column(
                    [
                        ft.Text(icon, size=24),
                        ft.Text(
                            label,
                            size=13,
                            weight=ft.FontWeight.BOLD,
                            text_align=ft.TextAlign.CENTER,
                        ),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=2,
                ),
                width=(CONTENT_WIDTH - 10) / 2,
                height=78,
                padding=8,
                alignment=ft.Alignment(0, 0),
                bgcolor="#FFF3C4" if highlight else ft.Colors.WHITE,
                border_radius=14,
                border=ft.Border.all(1, "#E0E0E0"),
                on_click=on_click,
                ink=True,
            )

        tiles = [
            tile("🎪", "イベント・曲", lambda e: show_events(), True),
            tile("🏕", "合宿の出欠", lambda e: show_camp_survey()),
            tile("🎶", "楽器歴", lambda e: show_instrument_years()),
        ]

        if is_admin:
            tiles += [
                tile("📅", "練習日を登録", lambda e: show_admin(), True),
                tile("👥", "合宿に来る人", lambda e: show_camp_admin_view()),
                tile("🔑", "合言葉", lambda e: show_passcode_settings()),
                tile("⚙", "管理者管理", lambda e: show_admin_management()),
            ]

        menu = ft.Row(
            controls=tiles,
            wrap=True,
            spacing=10,
            run_spacing=10,
            width=CONTENT_WIDTH,
        )

        # ---- ヘッダー ----

        role_label = "管理者" if is_admin else "部員"

        header = ft.Row(
            controls=[
                ft.Column(
                    [
                        ft.Text(
                            "🎺 BandMatch",
                            size=22,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            f"{current_user_name} さん（{role_label}）",
                            size=13,
                            color=ft.Colors.GREY_700,
                        ),
                    ],
                    spacing=0,
                ),
                ft.TextButton(
                    "ログアウト",
                    on_click=lambda e: show_login(),
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            width=CONTENT_WIDTH,
        )

        calendar_card = ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.IconButton(
                                icon=ft.Icons.CHEVRON_LEFT,
                                on_click=previous_month,
                            ),
                            calendar_title,
                            ft.IconButton(
                                icon=ft.Icons.CHEVRON_RIGHT,
                                on_click=next_month,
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
            padding=10,
            width=CONTENT_WIDTH,
            bgcolor=ft.Colors.WHITE,
            border_radius=14,
            border=ft.Border.all(1, "#E0E0E0"),
        )

        page.add(
            ft.Column(
                controls=[
                    header,
                    next_card,
                    menu,
                    calendar_card,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=12,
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
