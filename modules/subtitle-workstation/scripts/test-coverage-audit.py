"""Synthetic coverage regressions; no model, recordings or exam transcript required."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverage_audit import audit_transcript, exam_findings, row_of


def words(text, start, spacing=.25):
    return [{'word': ' ' + word, 'start': start + i * spacing,
             'end': start + (i + 1) * spacing, 'probability': .97}
            for i, word in enumerate(text.split())]


class CoverageTests(unittest.TestCase):
    def test_gap_speech_recovered_but_silence_kept(self):
        rows = [row_of(words('Before', 0)), row_of(words('After', 12))]
        real = words('Please listen', 3)
        seen = []
        def decode(a, b):
            seen.append((a, b))
            return real + words('Spurious', 8)
        result, report = audit_transcript(rows, [(0, .3), (2.9, 3.6), (12, 12.3)], 13, decode)
        self.assertEqual([r['text'].strip() for r in result], ['Before', 'Please listen', 'After'])
        self.assertEqual(len(set(seen)), 2)
        self.assertEqual(report['findings'], [])
        self.assertEqual(len(report['repairs']), 1)

    def test_mismatched_decodes_preserve_original(self):
        row = row_of(words('Ready', 0))
        alternatives = iter([words('River', 2), words('Rider', 2)])
        result, report = audit_transcript([row], [(0,.3),(1.9,2.5)], 6, lambda *_: next(alternatives))
        self.assertEqual(result, [row])
        self.assertEqual(report['findings'][0]['code'], 'uncovered_speech')

    def test_boundary_insertion_uses_timed_words(self):
        left = words('A small', 4)
        right = words('was here', 4.75)
        right[0]['probability'] = .12
        complete = left + words('bird', 4.5) + right
        rows, report = audit_transcript([row_of(left), row_of(right)], [(4,5.25)], 9,
                                        lambda *_: complete)
        self.assertEqual(rows, [row_of(complete)])
        self.assertEqual(report['repairs'][0]['code'], 'recovered_boundary_word')

    def test_boundary_disagreement_and_identical_crops(self):
        left = words('Some', 0)
        right = words('flew', .5)
        left[0]['probability'] = .05
        rows = [row_of(left),row_of(right)]
        alternatives = iter([left + words('birds', .25) + right, left + right])
        result, report = audit_transcript(rows, [(0,.75)], 3, lambda *_: next(alternatives))
        self.assertEqual(result, rows)
        self.assertEqual(report['findings'][0]['code'], 'uncertain_boundary')
        result, report = audit_transcript(rows, [(0,.75)], .75, lambda *_: left + right)
        self.assertEqual(report['findings'][0]['code'], 'uncertain_boundary')

    def test_quiet_answer_break_and_unvoiced_caption(self):
        rows = [row_of(words('Talk', 1)), row_of(words('Spurious', 10))]
        def no_decode(*_):
            self.fail('No new speech to decode')
        result, report = audit_transcript(rows, [(1,1.25)], 25, no_decode)
        self.assertEqual(result, rows)
        self.assertEqual([w['code'] for w in report['findings']], ['text_without_speech'])

    def test_initial_and_final_omissions(self):
        rows = [row_of(words('Middle', 3))]
        def decode(a, b):
            return [w for w in words('Start', .3)+words('End', 8.3) if a <= w['start'] < b]
        result, _ = audit_transcript(rows, [(.2,.8),(3,3.25),(8.2,8.8)], 10, decode)
        self.assertEqual([s['text'].strip() for s in result], ['Start','Middle','End'])

    def test_small_vad_overhang_is_not_a_second_utterance(self):
        row = row_of(words('One caption', 1))
        def unexpected(*_):
            self.fail('A VAD tail adjacent to its caption needs no decode')
        result, report = audit_transcript([row], [(.9,2.1)], 12, unexpected)
        self.assertEqual(result, [row])
        self.assertFalse(report['findings'])

    def test_range_and_single_question_are_distinct(self):
        text = 'Questions twenty to twenty-two are next. Question 20. Question twenty-two.'
        self.assertEqual(exam_findings([{'text':text}])[0]['numbers'], [21])
        self.assertFalse(exam_findings([{'text':'Question nine. An excerpt.'}]))

    def test_full_exam_and_non_exam(self):
        warnings = exam_findings([{'text':'College English Test, Band Six. Questions 1 and 2. Question one.'}])
        self.assertEqual(warnings[0]['numbers'], list(range(2,26)))
        self.assertEqual(warnings[1]['numbers'], list(range(3,26)))
        self.assertFalse(exam_findings([{'text':'There are some questions about the project.'}]))


if __name__ == '__main__':
    unittest.main()
