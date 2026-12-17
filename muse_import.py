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
    # 「アルト記譜ではAメジャー」「アルト記譜のキー: Dメジャー」「アルト記譜：Cメジャー」のどれも来る。
    # ここが読めないと移調できないので止める
    m = re.search(r"記譜(?:では|のキー)?\s*[:：]?\s*([A-G][♯#♭b]?)(メジャー|マイナー)", text)
    if not m:
        raise ValueError("「記譜では○メジャー/マイナー」が見つかりません")
    return parse_pitch(m.group(1)), m.group(2) == "マイナー", m.group(0)


def find_chords(text, key_phrase):
    # 記譜キーと同じ行の後ろにあるコードが、フレーズと同じ記譜のコード。
    # 括弧つき「（Bm7–E7–Amaj7）」の日と、括弧なし「　Dm7 – G7 – Cmaj7」の日がある
    rest = text[text.index(key_phrase) + len(key_phrase):].split("\n", 1)[0]
    m = re.search(r"[（(]([^）)]+)[）)]", rest)
    tokens = re.split(r"\s*[–\-]\s*", (m.group(1) if m else rest).strip())
    return [t.strip() for t in tokens if re.match(r"\s*[A-G]", t)]


def find_memo(text):
    # 「なぜ効くか:」「5分練習:」の段落を演奏のメモとして画面に出す。無い日は空で取りこみは続ける。
    # 見出しと同じ行に本文がある日と、見出しだけの行の次から本文が続く日がある
    lines = text.splitlines()
    memos = []
    for i, line in enumerate(lines):
        m = re.match(r"\s*(なぜ効くか|5分練習)\s*[:：]?\s*(.*)$", line)
        if not m:
            continue
        body = m.group(2).strip()
        if not body:
            following = []
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    break
                following.append(nxt.strip())
            body = "".join(following)
        if body:
            memos.append(f"{m.group(1)}: {body}")
    return "\n".join(memos)


def find_phrase_segments(text):
    # 「|」で区切った1行の日は、その区切りがコードごとのまとまり
    for line in text.splitlines():
        if "|" in line and re.match(r"\s*[|A-G]", line) and len(re.findall(r"[A-G]", line)) >= 3:
            return line.split("|")
    # 「フレーズ」の見出しの下に「Dm7：E – F – A – C」とコードごとに1行ずつ書く日もある。
    # 「2小節目（Cmaj7）」のような小節の見出しは音ではないので飛ばす
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().startswith("フレーズ")), None)
    if start is not None:
        segments = []
        for line in lines[start + 1:]:
            if not line.strip():
                break
            if "小節目" in line or line.strip().startswith("※"):
                continue
            seg = re.sub(r"^\s*[A-G][^\s：:]*\s*[：:]\s*", "", line)
            if re.match(r"\s*[A-G]", seg):
                segments.append(seg)
        if segments:
            return segments
    raise ValueError("音名の行が見つかりません")


# 「（E – D♯ – C♯ は3連符）」の3連符の組と、「D（4分）」のような長さつきの音
SEGMENT_TOKEN = re.compile(
    r"[（(]([^（）()]*?)\s*は?\s*3連符?[）)]"
    r"|([A-G][♯#♭b]?)\s*(?:[（(]\s*(付点)?\s*(全|\d+)分?(?:音符)?\s*[）)])?")


def parse_segment(seg):
    # 長さの書いていない音は None。8分音符として扱い、最後の音だけは長めに伸ばす
    items = []
    for m in SEGMENT_TOKEN.finditer(seg):
        if m.group(1) is not None:
            items += [(*parse_pitch(p), 1 / 3) for p in re.findall(r"[A-G][♯#♭b]?", m.group(1))]
            continue
        duration = None
        if m.group(4):
            duration = 4.0 if m.group(4) == "全" else 4 / int(m.group(4))
            if m.group(3):
                duration *= 1.5
        items.append((*parse_pitch(m.group(2)), duration))
    return items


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
    for i, (letter, acc, given) in enumerate(flat):
        octave = START_OCTAVE if prev is None else nearest_octave(letter, acc, prev)
        prev = 12 * (octave + 1) + NATURAL[LETTERS.index(letter)] + acc
        is_last = i == len(flat) - 1
        if is_last and given is None:
            # 「最後は長めに」なので小節の残りいっぱい。残りが2拍未満なら次の小節で全音符
            left = 4 - beat % 4
            if left < 2:
                beat += left
                left = 4.0
            duration = left
        else:
            duration = 0.5 if given is None else given
        nl, na, no = transpose_pitch(letter, acc, octave, letter_shift, semi_shift)
        notes.append({"barIndex": int(beat // 4), "beatInBar": beat % 4,
                      "duration": duration, "letter": nl, "octave": no, "accidental": na})
        # 3連符(1/3拍)を足すと 3.999… のように誤差が残り小節の判定がずれるので、
        # 3連符と8分・16分のどれも表せる1/12拍の目盛りに合わせる
        beat = round((beat + duration) * 12) / 12
    return notes


def transpose_chord(chord, letter_shift, semi_shift):
    m = re.match(r"([A-G][♯#♭b]?)(.*)", chord)
    letter, acc = parse_pitch(m.group(1))
    nl, na, _ = transpose_pitch(letter, acc, 4, letter_shift, semi_shift)
    return nl + {1: "#", -1: "b", 0: ""}.get(na, "") + m.group(2)


# メモの中の音名(C♯)とコード名(Em7b5)。「3rd」「♭7th」「VからI」のような度数は拾わない
MEMO_NAME = re.compile(
    r"(?<![A-Za-z0-9{])([A-G][♯#♭b]?(?:maj|min|m|dim|aug|sus|alt|add|ø|°|\+|\d|[♯#♭b]\d)*)(?![A-Za-z])")


def mark_memo_names(memo, letter_shift, semi_shift):
    # 楽譜と同じくCへ移して{}で囲んでおく。アプリはキーを選び直したとき{}の中だけを
    # 移調するので、日本語の文中の英字を音名と取り違えて書き換えることがない
    def repl(m):
        name = m.group(1).replace("♯", "#").replace("♭", "b")
        return "{" + transpose_chord(name, letter_shift, semi_shift) + "}"
    return MEMO_NAME.sub(repl, memo)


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
    (key_letter, key_acc), is_minor, key_phrase = find_written_key(text)
    # 記譜キー→Cへ。下に移すか上に移すかは、音域が大きく動かない近い方を選ぶ
    letter_shift = (0 - LETTERS.index(key_letter)) % 7
    semi_shift = (0 - (NATURAL[LETTERS.index(key_letter)] + key_acc)) % 12
    if semi_shift > 6:
        semi_shift -= 12
        letter_shift -= 7
    segments = [s for s in (parse_segment(seg) for seg in find_phrase_segments(text)) if s]
    chords = find_chords(text, key_phrase)
    if len(chords) != len(segments):
        print(f"注意: コード{len(chords)}個と区切り{len(segments)}個の数が合いません", file=sys.stderr)
    notes = build_notes(segments, letter_shift, semi_shift)
    bars = build_bars(segments, chords, notes, letter_shift, semi_shift)
    file_id = f"muse_{date}"
    title = f"Muse {date} {subtitle}".strip()
    tune = {"id": file_id, "title": title, "key": "C", "bars": bars,
            "chordsDisplay": " | ".join(" ".join(b) for b in bars), "notes": notes}
    # iReal Proへ書き出すときにマイナーのキー(C-など)で開くための印
    if is_minor:
        tune["mode"] = "Minor"
    memo = find_memo(text)
    if memo:
        tune["tip"] = mark_memo_names(memo, letter_shift, semi_shift)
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
