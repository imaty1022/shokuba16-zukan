"""data/today.json と posts/<日付>/*.jpg をInstagramにカルーセル投稿する。

usage: python -m bot.publish           投稿
       python -m bot.publish --whoami  トークンから見えるIGアカウントのIDを出す(IG_USER_ID の確認用)
止まる仕組み: アカウント単位で通らないエラー(スパム判定のブロック、トークン無効、権限不足など)を受けたら
  data/PAUSED に理由を書いて止まる。ファイルがある間は定時実行が何もしない。再開はファイルを消してコミット。
環境変数: IG_USER_ID, IG_ACCESS_TOKEN, IMAGE_BASE_URL (画像を公開しているURLの親。末尾スラッシュなし)
トークンは Meta の統合ログイン(Unified login)で発行したシステムユーザーアクセストークン。無期限なので更新は不要。
"""
import json
import os
import random
import sys
import time
from pathlib import Path

import requests

from bot.generate import HISTORY, ROOT, TODAY, load_history

API = f'https://graph.facebook.com/{os.environ.get("IG_API_VERSION", "v26.0")}'
PAUSE = ROOT / "data" / "PAUSED"

# 翌日に再実行しても通らない(=毎日ぶつけると悪化しうる)エラー
# 4/17/32/613: 回数制限・ブロック  10/200: 権限  190: トークン無効  2207051: スパム判定でブロック
STOP_CODES = {4, 10, 17, 32, 190, 200, 613}
STOP_SUBCODES = {2207051}


def pause(reason):
    PAUSE.write_text(f"{time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n{reason}\n"
                     "再開するときはこのファイルを消してコミットする\n")


def call(method, path, **params):
    params["access_token"] = os.environ["IG_ACCESS_TOKEN"]
    r = requests.request(method, f"{API}/{path}", params=params, timeout=60)
    if not r.ok:
        msg = f"Instagram API error {r.status_code}: {r.text}"
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        if err.get("error_subcode") in STOP_SUBCODES or err.get("code") in STOP_CODES:
            pause(msg)
            msg += f"\n→ 自動投稿を止めた({PAUSE.relative_to(ROOT)} を作成)"
        raise SystemExit(msg)
    return r.json()


# 準備完了の問い合わせ間隔(秒)。Meta の推奨は「1分に1回程度・5分まで」。
# 画像は数秒で終わることが多いので最初だけ短くし、あとは間をあける(計 約5分)
POLL_WAITS = (10, 20, 30, 60, 60, 60, 60)


def wait_ready(container_id):
    for wait in POLL_WAITS:
        time.sleep(wait)
        status = call("GET", container_id, fields="status_code")["status_code"]
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise SystemExit(f"container {container_id}: {status}")
    raise SystemExit(f"container {container_id}: timeout")


def check_quota(user):
    """24時間あたりの投稿枠に空きがあるか。枠は時間で戻るので、埋まっていても止めない(その日だけ見送る)"""
    data = call("GET", f"{user}/content_publishing_limit", fields="quota_usage,config")["data"]
    usage = data[0].get("quota_usage", 0) if data else 0
    total = (data[0].get("config") or {}).get("quota_total", 0) if data else 0
    print(f"投稿枠: {usage}/{total or '?'} (直近24時間)")
    if total and usage >= total:
        raise SystemExit(f"投稿枠が埋まっている({usage}/{total})。今日は見送り")


def publish():
    if PAUSE.exists():
        raise SystemExit(f"停止中: {PAUSE.relative_to(ROOT)}\n{PAUSE.read_text()}")
    post = json.loads(TODAY.read_text())
    history = load_history()
    if any(h["date"] == post["date"] for h in history):
        raise SystemExit("今日はすでに投稿済み")          # 二重投稿防止
    user = os.environ["IG_USER_ID"]
    base = os.environ["IMAGE_BASE_URL"]
    images = sorted((ROOT / "posts" / post["date"]).glob("*.jpg"))
    check_quota(user)
    children = []
    for i, img in enumerate(images):
        if i:
            time.sleep(random.uniform(3, 8))              # 連打に見えないよう間をあける
        url = f'{base}/posts/{post["date"]}/{img.name}'
        cid = call("POST", f"{user}/media", image_url=url, is_carousel_item="true")["id"]
        wait_ready(cid)
        children.append(cid)
    parent = call("POST", f"{user}/media", media_type="CAROUSEL",
                  children=",".join(children), caption=post["caption"])["id"]
    wait_ready(parent)
    media_id = call("POST", f"{user}/media_publish", creation_id=parent)["id"]

    history.append({k: post.get(k) for k in ("date", "key", "format", "category", "title")} | {"media_id": media_id})
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1))
    print(f"published: {media_id}")


def whoami():
    user = os.environ.get("IG_USER_ID")
    if user:
        me = call("GET", user, fields="id,username,media_count")
        print(f'IG_USER_ID OK: {me["id"]}  @{me.get("username")}  投稿数 {me.get("media_count")}')
        return
    pages = call("GET", "me/accounts", fields="name,instagram_business_account{id,username}")
    for page in pages.get("data", []):
        ig = page.get("instagram_business_account")
        if ig:
            print(f'{ig["id"]}  @{ig.get("username")}  (Page: {page["name"]})')
    if not any(page.get("instagram_business_account") for page in pages.get("data", [])):
        print("IGアカウントが見つからない。Meta の画面でトークン生成時に表示されるIDを使う")


if __name__ == "__main__":
    whoami() if "--whoami" in sys.argv else publish()
