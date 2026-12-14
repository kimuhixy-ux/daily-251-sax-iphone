"""Museから毎朝届く「ジャズお題」メールの音名を、Museカテゴリーの楽譜JSONに変える。

使い方: python3 muse_import.py 本文.txt 2026-12-14 "ii–V–I"
  本文.txt … メール本文をそのまま保存したもの
  2番目 … 日付(ファイル名と曲名に使う)
  3番目 … 件名の日付より後ろ(曲名に使う。省略可)

メールはアルト記譜で届くが、アプリは「Cのキーの記譜音」で持って
キー・楽器の切り替えで移調する作りなので、ここでCへ移してから保存する。
"""
import json
import re
import sys
from pathlib import Path

DIR = Path(__file__).parent / "data" / "muse_scores"
LETTERS = "CDEFGAB"
NATURAL = [0, 2, 4, 5, 7, 9, 11]
# アプリの既存データ(E4〜A5あたり)と同じ音域に始まりの音を置くため
START_OCTAVE = 4


def parse_pitch(token):
    m = re.fullmatch(r"([A-G])([♯#♭b]?)", token.strip())
    if not m:
        raise ValueError(f"音名として読めません: {token!r}")
    acc = {"♯": 1, "#": 1, "♭": -1, "b": -1}.get(m.group(2), 0)
    return m.group(1), acc


def find_written_key(text):
    # 「アルト記譜ではAメジャー」の形。ここが読めないと移調できないので止める
    m = re.search(r"記譜では([A-G][♯#♭b]?)(メジャー|マイナー)", text)
    if not m:
        raise ValueError("「記譜では○メジャー/マイナー」が見つかりません")
    return parse_pitch(m.group(1)), m.group(2) == "マイナー", m.group(0)


def find_chords(text, key_phrase):
    # 記譜キーの直後の(Bm7–E7–Amaj7)がフレーズと同じ記譜のコード
    after = text[text.index(key_phrase):]
    m = re.search(r"[（(]([^）)]+)[）)]", after)
    return re.split(r"\s*[–\-]\s*", m.group(1).strip()) if m else []


def find_phrase_line(text):
    for line in text.splitlines():
        if "|" in line and re.match(r"\s*[A-G]", line):
            return line
    raise ValueError("音名の行(| で区切られた行)が見つかりません")


def transpose_pitch(letter, acc, octave, letter_shift, semi_shift):
    # 文字(音名)と半音の両方をずらすと、♯♭の綴りがキーに合ったまま移せる
    li = LETTERS.index(letter)
    midi = 12 * (octave + 1) + NATURAL[li] + acc + semi_shift
    nli = (li + letter_shift) % 7
    noct = octave + (li + letter_shift) // 7
    nacc = midi - (12 * (noct + 1) + NATURAL[nli])
    return LETTERS[nli], nacc, noct


def nearest_octave(letter, acc, prev_midi):
    # 音名だけで高さが書かれていないので、前の音からいちばん近い高さを選ぶ
    base = NATURAL[LETTERS.index(letter)] + acc
    best = min(range(2, 7), key=lambda o: abs(12 * (o + 1) + base - prev_midi))
    return best


def build_notes(segments, letter_shift, semi_shift):
    notes, beat, prev = [], 0.0, None
    flat = [p for seg in segments for p in seg]
    for i, (letter, acc) in enumerate(flat):
        octave = START_OCTAVE if prev is None else nearest_octave(letter, acc, prev)
        prev = 12 * (octave + 1) + NATURAL[LETTERS.index(letter)] + acc
        is_last = i == len(flat) - 1
        if is_last:
            # 「最後は長めに」なので小節の残りいっぱい。残りが2拍未満なら次の小節で全音符
            left = 4 - beat % 4
            if left < 2:
                beat += left
                left = 4.0
            duration = left
        else:
            duration = 0.5
        nl, na, no = transpose_pitch(letter, acc, octave, letter_shift, semi_shift)
        notes.append({"barIndex": int(beat // 4), "beatInBar": beat % 4,
                      "duration": duration, "letter": nl, "octave": no, "accidental": na})
        beat += duration
    return notes


def transpose_chord(chord, letter_shift, semi_shift):
    m = re.match(r"([A-G][♯#♭b]?)(.*)", chord)
    letter, acc = parse_pitch(m.group(1))
    nl, na, _ = transpose_pitch(letter, acc, 4, letter_shift, semi_shift)
    return nl + {1: "#", -1: "b", 0: ""}.get(na, "") + m.group(2)


def build_bars(segments, chords, notes, letter_shift, semi_shift):
    # 各区切りの頭の音がある小節に、その区切りのコードを置く
    total_bars = notes[-1]["barIndex"] + 1
    bars = [[] for _ in range(total_bars)]
    idx = 0
    for seg, chord in zip(segments, chords):
        bars[notes[idx]["barIndex"]].append(transpose_chord(chord, letter_shift, semi_shift))
        idx += len(seg)
    return bars


def main():
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    date = sys.argv[2]
    subtitle = sys.argv[3] if len(sys.argv) > 3 else ""
    (key_letter, key_acc), _is_minor, key_phrase = find_written_key(text)
    # 記譜キー→Cへ。下に移すか上に移すかは、音域が大きく動かない近い方を選ぶ
    letter_shift = (0 - LETTERS.index(key_letter)) % 7
    semi_shift = (0 - (NATURAL[LETTERS.index(key_letter)] + key_acc)) % 12
    if semi_shift > 6:
        semi_shift -= 12
        letter_shift -= 7
    segments = [[parse_pitch(t) for t in re.split(r"\s*[–\-]\s*", seg.strip()) if t.strip()]
                for seg in find_phrase_line(text).split("|")]
    chords = find_chords(text, key_phrase)
    if len(chords) != len(segments):
        print(f"注意: コード{len(chords)}個と区切り{len(segments)}個の数が合いません", file=sys.stderr)
    notes = build_notes(segments, letter_shift, semi_shift)
    bars = build_bars(segments, chords, notes, letter_shift, semi_shift)
    file_id = f"muse_{date}"
    title = f"Muse {date} {subtitle}".strip()
    tune = {"id": file_id, "title": title, "key": "C", "bars": bars,
            "chordsDisplay": " | ".join(" ".join(b) for b in bars), "notes": notes}
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{file_id}.json").write_text(json.dumps(tune, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    manifest_path = DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else []
    # 同じ日を取りこみ直したときに二重登録しないため
    manifest = [e for e in manifest if e["id"] != file_id]
    manifest.append({"id": file_id, "title": title, "file": f"{file_id}.json"})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{title}: {tune['chordsDisplay']} / {len(notes)}音")


if __name__ == "__main__":
    main()
