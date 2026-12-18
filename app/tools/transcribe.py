"""
transcribe.py - transcribe the helpline recording ONCE and cache the result.

This is the audio-ingestion step of the pipeline (scenario E5). It uses Groq's
free Whisper API (the same key the assistant uses), reads
data/documents/19_Helpline_Recordings/helpline_recording_0412.wav, and writes
app/cache/audio_transcript.json keyed by claim number. The deployed service then
needs no audio API calls at question time.

Run once, from the repository folder, with a Groq key in app/.env:
    python app/tools/transcribe.py

Fallback: if you have faster-whisper installed, pass --local to transcribe on
your laptop with no API call:
    python app/tools/transcribe.py --local
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
ROOT = os.path.dirname(APP)
WAV = os.path.join(ROOT, "data", "documents", "19_Helpline_Recordings",
                   "helpline_recording_0412.wav")
OUT = os.path.join(APP, "cache", "audio_transcript.json")

MONTHS = ("january february march april may june july august september "
          "october november december").split()


def load_env():
    env = os.path.join(APP, ".env")
    if os.path.exists(env):
        for line in open(env, encoding="utf-8-sig"):
            k, eq, v = line.strip().partition("=")
            if eq and not k.startswith("#") and v.strip():
                os.environ.setdefault(k.strip(), v.strip())


def transcribe_groq():
    from openai import OpenAI
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        sys.exit("No GROQ_API_KEY in app/.env. Add one, or run with --local.")
    client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=key)
    with open(WAV, "rb") as f:
        # whisper-large-v3-turbo is on Groq's free plan; swap if the id changes.
        r = client.audio.transcriptions.create(model="whisper-large-v3-turbo", file=f)
    return r.text


def transcribe_local():
    from faster_whisper import WhisperModel
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(WAV)
    return " ".join(s.text for s in segments)


def parse_date(text):
    """Find a 'DD Month YYYY' or 'Month DD' date in the transcript."""
    t = text.lower()
    m = re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")(?:\s+(\d{4}))?", t)
    if m:
        day = int(m.group(1))
        month = MONTHS.index(m.group(2)) + 1
        year = int(m.group(3)) if m.group(3) else 2026
        return f"{year:04d}-{month:02d}-{day:02d}"
    m = re.search(r"(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?", t)
    if m:
        month = MONTHS.index(m.group(1)) + 1
        day = int(m.group(2))
        return f"2026-{month:02d}-{day:02d}"
    return None


def main():
    load_env()
    if not os.path.exists(WAV):
        sys.exit(f"Recording not found: {WAV}")
    local = "--local" in sys.argv
    print(f"Transcribing {os.path.basename(WAV)} via {'faster-whisper (local)' if local else 'Groq Whisper'} ...")
    text = transcribe_local() if local else transcribe_groq()
    print("\n--- transcript ---\n" + text.strip() + "\n------------------\n")
    claim = re.search(r"CL-?\s?\d{2}-?\s?\d{7}", text.replace(" ", ""))
    claim_no = claim.group(0) if claim else None
    if claim_no:
        claim_no = re.sub(r"(CL)(\d{2})(\d{7})", r"\1-\2-\3", claim_no.replace("-", "").replace("CL", "CL"))
        m = re.match(r"CL-?(\d{2})-?(\d{7})", claim.group(0).replace(" ", ""))
        if m:
            claim_no = f"CL-{m.group(1)}-{m.group(2)}"
    call_date = parse_date(text)
    print(f"Detected claim: {claim_no}   call date: {call_date}")
    data = {"by_claim": {}}
    if os.path.exists(OUT):
        try:
            data = json.load(open(OUT, encoding="utf-8"))
            data.setdefault("by_claim", {})
        except Exception:
            pass
    if claim_no:
        data["by_claim"][claim_no] = {
            "call_date": call_date,
            "source": "19_Helpline_Recordings/helpline_recording_0412.wav",
            "transcript": text.strip()[:2000],
        }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(data, open(OUT, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"Wrote {OUT}")
    if not call_date:
        print("NOTE: couldn't parse a date from the transcript. Open the file above and set "
              '"call_date" to the date of the call (YYYY-MM-DD); the resolve-by date is call + 14 days.')


if __name__ == "__main__":
    main()
