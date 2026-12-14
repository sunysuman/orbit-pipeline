import os, json, pathlib
import requests

OUT = pathlib.Path("out")
VIDEO = OUT / "final.mp4"
META = json.loads((OUT / "metadata.json").read_text(encoding="utf-8"))


def clean(text):
    return text.replace("<", "").replace(">", "")


def hashtags(tags):
    result = []
    for t in tags[:3]:
        h = "".join(ch for ch in str(t).title() if ch.isalnum())
        if h:
            result.append("#" + h)
    return " ".join(result)


def access_token():
    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["YT_CLIENT_ID"],
            "client_secret": os.environ["YT_CLIENT_SECRET"],
            "refresh_token": os.environ["YT_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        },
        timeout=60,
    )
    if r.status_code != 200:
        raise SystemExit(f"Token error {r.status_code}: {r.json().get('error')}")
    return r.json()["access_token"]


def main():
    tags = [clean(str(t)) for t in META.get("tags", [])]
    kept, total = [], 0
    for t in tags:
        if total + len(t) + 1 > 450:
            break
        kept.append(t)
        total += len(t) + 1

    description = clean(META["description"]).strip() + "\n\n" + hashtags(tags)
    body = {
        "snippet": {
            "title": clean(META["title"])[:100],
            "description": description[:4900],
            "tags": kept,
            "categoryId": "28",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
    }

    token = access_token()
    size = VIDEO.stat().st_size
    init = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
        json=body,
        timeout=60,
    )
    if init.status_code != 200:
        raise SystemExit(f"Upload start failed {init.status_code}: {init.text[:400]}")

    with open(VIDEO, "rb") as f:
        up = requests.put(
            init.headers["Location"],
            data=f,
            headers={"Content-Length": str(size), "Content-Type": "video/mp4"},
            timeout=3600,
        )
    if up.status_code not in (200, 201):
        raise SystemExit(f"Upload failed {up.status_code}: {up.text[:400]}")
    print("Uploaded as PRIVATE. Video id:", up.json().get("id"))


if __name__ == "__main__":
    main()
