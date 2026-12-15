import os, io, json, base64, subprocess, time, math, pathlib
import requests
import numpy as np
import soundfile as sf
from PIL import Image

TOPIC = os.environ.get("TOPIC") or "What If the Moon Disappeared Overnight?"
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
CF_ACCOUNT = os.environ["CF_ACCOUNT_ID"]
CF_TOKEN = os.environ["CF_API_TOKEN"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")

OUT = pathlib.Path("out")
OUT.mkdir(exist_ok=True)

STYLE = (
    "Flat minimalist vector illustration, a simple white stick-figure character with a round head, "
    "two small black dot eyes, a small curved mouth, and thin limbs, deep navy and purple space background, "
    "clean shapes, soft glow, wide composition with the subject in the center, no text, no letters. "
)


def run(cmd):
    print(" ".join(cmd[:6]), "...", flush=True)
    subprocess.run(cmd, check=True)


def get_script(topic):
    prompt = f"""You write scripts for an English YouTube channel called Orbit What If: animated explainers about space and science for an American audience.
Write a script for a video titled: "{topic}"
Rules:
- 26 to 30 scenes, total narration about 850 to 950 words (about 6 minutes).
- Friendly, curious, clear tone. Strong hook in scene 1. Short sentences.
- Only well-established science. If something is debated, say so. Never invent statistics.
- Each scene has "narration" (1 to 3 sentences, spoken aloud, no stage directions) and "image_prompt" (one sentence describing the visual: what the stick figure and objects are doing; no text in the image).
- Also return "title", "description" (two short paragraphs, ending with the line: New videos every Thursday and Saturday.), "tags" (list of 8), and "claims_to_verify" (list of the 5 most important factual claims).
Return only JSON with the keys: title, description, tags, claims_to_verify, scenes."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.8},
    }
    headers = {"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"}
    for attempt in range(4):
        try:
            r = requests.post(url, headers=headers, json=body, timeout=300)
            if r.status_code == 200:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text)
            print("Gemini error", r.status_code, r.text[:200], flush=True)
        except (requests.exceptions.RequestException, ValueError, KeyError) as e:
            print("Gemini problem:", type(e).__name__, flush=True)
        time.sleep(10 * (attempt + 1))
    raise RuntimeError("Gemini failed")


def make_image(prompt, path):
    url = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    headers = {"Authorization": f"Bearer {CF_TOKEN}"}
    for attempt in range(4):
        r = requests.post(url, headers=headers, json={"prompt": STYLE + prompt, "steps": 4}, timeout=120)
        if r.status_code == 200:
            raw = base64.b64decode(r.json()["result"]["image"])
            Image.open(io.BytesIO(raw)).convert("RGB").save(path, quality=92)
            return
        print("Image error", r.status_code, r.text[:200], flush=True)
        if r.status_code == 429 and "daily free allocation" in r.text:
            print("Cloudflare free daily limit is finished. Run again after 5:30 AM IST.", flush=True)
            raise SystemExit(3)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("Image generation failed")


def make_voice(scenes):
    from kokoro import KPipeline
    pipe = KPipeline(lang_code="a")
    for i, s in enumerate(scenes):
        wav = OUT / f"s{i:02d}.wav"
        if wav.exists():
            continue
        parts = []
        for _, _, audio in pipe(s["narration"], voice="am_michael", speed=0.95):
            parts.append(audio.numpy() if hasattr(audio, "numpy") else np.array(audio))
        parts.append(np.zeros(int(24000 * 0.35), dtype=np.float32))
        sf.write(str(wav), np.concatenate(parts), 24000)


def build_scene(i):
    img = OUT / f"img{i // 2:02d}.jpg"
    wav = OUT / f"s{i:02d}.wav"
    mp4 = OUT / f"s{i:02d}.mp4"
    if mp4.exists():
        return
    frames = int(math.ceil(sf.info(str(wav)).duration * 25))
    fc = (
        "[0:v]split[a][b];"
        "[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,boxblur=40[bg];"
        "[b]scale=-2:1080[fg];"
        "[bg][fg]overlay=(W-w)/2:0,scale=3840:2160,"
        f"zoompan=z='min(zoom+0.0005,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1920x1080:fps=25,"
        "format=yuv420p[v]"
    )
    run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(img), "-i", str(wav),
        "-filter_complex", fc, "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-ar", "44100", "-ac", "1", "-shortest", str(mp4),
    ])


def main():
    meta_path = OUT / "metadata.json"
    if meta_path.exists():
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        print("Reusing the saved script", flush=True)
    else:
        data = get_script(TOPIC)
        meta_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    scenes = data["scenes"]
    words = sum(len(s["narration"].split()) for s in scenes)
    print(f"{len(scenes)} scenes, {words} words", flush=True)

    # one image for every two scenes, to save the free daily image limit
    n_images = (len(scenes) + 1) // 2
    for j in range(n_images):
        path = OUT / f"img{j:02d}.jpg"
        if path.exists():
            continue
        make_image(scenes[j * 2]["image_prompt"], path)
        print("image", j + 1, "of", n_images, flush=True)

    make_voice(scenes)
    for i in range(len(scenes)):
        build_scene(i)

    (OUT / "list.txt").write_text("".join(f"file 's{i:02d}.mp4'\n" for i in range(len(scenes))))
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(OUT / "list.txt"), "-c", "copy", str(OUT / "final.mp4")])
    Image.open(OUT / "img00.jpg").resize((1280, 720)).save(OUT / "thumbnail.jpg", quality=90)
    print("Done", flush=True)


if __name__ == "__main__":
    main()
