"""Find omissions in a first-pass transcript using local speech activity and two fresh decodes."""
import re

from boundary_repair import key


def gap_regions(rows, speech, duration):
    """Return uncovered speech clusters and the free interval each cluster belongs to."""
    covered_end = 0.0
    pos = 0
    for row in [*rows, {'start': duration, 'end': duration}]:
        limit = row['start']
        if limit - covered_end >= 1.5:
            while pos < len(speech) and speech[pos][1] <= covered_end:
                pos += 1
            cluster = None
            for i in range(pos, len(speech)):
                left, right = speech[i]
                if left >= limit:
                    break
                # Decoder and VAD endpoints differ slightly. A short tail of a
                # continuous, already-captioned utterance is not a new cue.
                attached = left < covered_end or right > limit
                left, right = max(left, covered_end), min(right, limit)
                if attached and right - left < .85:
                    continue
                if right - left < .50:
                    continue
                if cluster and left - cluster[1] < 2 and right - cluster[0] <= 22:
                    cluster[1] = right
                else:
                    if cluster:
                        yield (*cluster, covered_end, limit)
                    cluster = [left, right]
            if cluster:
                yield (*cluster, covered_end, limit)
        covered_end = max(covered_end, row['end'])


def row_of(words):
    return {'start': words[0]['start'], 'end': words[-1]['end'],
            'text': ' ' + ' '.join(w['word'].strip() for w in words), 'words': words}


def context_windows(start, end, duration):
    windows = []
    for lead, tail in ((.35, .45), (2.4, 1.8)):
        window = (max(0., start - lead), min(duration, end + tail))
        if window not in windows:
            windows.append(window)
    return windows


def tokens(words):
    return [key(w['word']) for w in words]


def consistent(first, second):
    return (bool(first) and tokens(first) == tokens(second)
            and all(abs(a['end'] - b['end']) <= .85 for a, b in zip(first, second)))


def ordered(words):
    return (all(w['start'] < w['end'] for w in words)
            and all(a['end'] <= b['start'] for a, b in zip(words, words[1:])))


def inside_speech(word, speech):
    middle = (word['start'] + word['end']) / 2
    return any(a - .22 <= middle <= b + .22 for a, b in speech)


def boundary_match(decoded, left, right):
    """Keep every original token; permit only a short insertion at the join."""
    words = tokens(decoded)
    before, after = tokens(left), tokens(right)
    matches = []
    for i in range(len(words) - len(before) - len(after) + 1):
        if words[i:i + len(before)] != before:
            continue
        join = i + len(before)
        for count in range(5):
            stop = join + count
            if words[stop:stop + len(after)] == after:
                matches.append((count, decoded[i:stop + len(after)]))
    return matches[0] if len(matches) == 1 else (None, [])


def notice(code, start, end, message):
    return {'code': code, 'start_ms': round(start * 1000), 'end_ms': round(end * 1000),
            'message': message}


def audit_transcript(rows, speech, duration, decode):
    """decode(start, end) returns timed words on the original audio clock."""
    findings = []
    repairs = []
    additions = []
    for start, end, lo, hi in gap_regions(rows, speech, duration):
        # Include a little onset/release context, never crossing existing cues.
        low, high = max(lo, start - .25), min(hi, end + .25)
        nearby = [(a, b) for a, b in speech if a < high and b > low]
        checks = []
        for a, b in context_windows(start, end, duration):
            words = [w for w in decode(a, b) if low <= (w['start'] + w['end']) / 2 <= high]
            checks.append(words)
        if (len(checks) == 2 and consistent(*checks) and ordered(checks[0])
                and all(lo <= w['start'] < w['end'] <= hi and inside_speech(w, nearby)
                        for w in checks[0])):
            added = row_of(checks[0])
            if not additions or additions[-1]['end'] <= added['start']:
                additions.append(added)
                repairs.append(notice('recovered_speech', start, end, '两次复识一致，已补入人声空档。'))
                continue
        findings.append(notice('uncovered_speech', start, end, '此处检测到人声，请核对是否漏句。'))

    result = []
    for row in rows:
        left = result[-1]['words'] if result else []
        right = row['words']
        candidate = (left and right and abs(right[0]['start'] - left[-1]['end']) <= .6
                     and min(left[-1]['probability'], right[0]['probability']) < .30)
        if candidate:
            start, end = result[-1]['start'], row['end']
            checks = []
            if end - start <= 24:
                for a, b in context_windows(start, end, duration):
                    checks.append(boundary_match(decode(a, b), left, right))
            if len(checks) == 2 and consistent(checks[0][1], checks[1][1]):
                count, matched = checks[0]
                if count == 0:
                    result.append(row)
                    continue
                inserted = matched[len(left):len(left) + count]
                if (all(inside_speech(w, speech) for w in inserted)
                        and matched[0]['start'] >= start - .4 and matched[-1]['end'] <= end + .4):
                    # Preserve spelling/punctuation of the first pass outside the insertion.
                    words = [dict(w) for w in matched]
                    for word, original in zip(words[:len(left)] + words[len(left)+count:], left + right):
                        word['word'] = original['word']
                    words[0]['start'] = max(start, words[0]['start'])
                    words[-1]['end'] = min(end, words[-1]['end'])
                    if ordered(words):
                        result[-1] = {**row_of(words), 'start': start, 'end': end}
                        repairs.append(notice('recovered_boundary_word', inserted[0]['start'],
                                              inserted[-1]['end'], '两次复识一致，已补入交界处的漏词。'))
                        continue
            findings.append(notice('uncertain_boundary', left[-1]['start'], right[0]['end'],
                                   '片段交界处词置信度较低，请试听。'))
        result.append(row)
    for row in rows:
        if not any(a < row['end'] and b > row['start'] for a, b in speech):
            findings.append(notice('text_without_speech', row['start'], row['end'],
                                   '该条字幕未检出对应人声，请核对答题静音。'))
    return sorted(result + additions, key=lambda r: r['start']), {'repairs': repairs, 'findings': findings}


_NUMBERS = 'one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty'.split()
_NAMES = {word: i for i, word in enumerate(_NUMBERS, 1)}
_NAMES.update({'twenty ' + word: 20 + i for i, word in enumerate(_NUMBERS[:5], 1)})
_NUMBER = r'(?:\d{1,2}|' + '|'.join(sorted(_NAMES, key=len, reverse=True)) + r')\b'
_CUE = re.compile(r'\b(question|questions)\s+(' + _NUMBER + r')(?:\s*(?:to|through|and|[-–])\s*(' + _NUMBER + r'))?', re.I)


def exam_findings(segments):
    # Joining also accommodates a range announcement split across ASR rows.
    text = ' '.join(s['text'].lower() for s in segments)
    text = re.sub(r'twenty-(?=[a-z])', 'twenty ', text)
    singles, groups = set(), set()
    for cue in _CUE.finditer(text):
        kind, first, last = cue.groups()
        n = int(first) if first.isdigit() else _NAMES[first]
        if kind == 'question' and 1 <= n <= 25:
            singles.add(n)
        elif kind == 'questions' and last:
            m = int(last) if last.isdigit() else _NAMES[last]
            if 1 <= n < m <= 25:
                groups.update(range(n, m + 1))
    full = re.search(r'college english test\W+(?:band\s+)?(?:4|6|four|six)\b', text[:500])
    expected = set(range(1, 26)) if full else groups.copy()
    if len(singles) >= 2:
        expected.update(range(min(singles), max(singles) + 1))
    warnings = []
    for missing, code, label in [(expected - singles, 'missing_question', '缺少独立题号'),
                                 (expected - groups if full or groups else set(),
                                  'missing_question_group', '缺少题组提示覆盖')]:
        if missing:
            numbers = sorted(missing)
            warnings.append({'code': code, 'numbers': numbers,
                             'message': label + '：' + '、'.join(map(str, numbers)) + '，请核对原音。'})
    return warnings
