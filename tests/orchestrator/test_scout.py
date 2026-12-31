import contextlib
import copy
import datetime
import io
import json
import unittest
import urllib.error

from orchestrator import modelscope, scout
from orchestrator.data_contract import read_json

TODAY = datetime.date(2026, 12, 31)
REGISTER = {"schema": 1, "topics": {"negocio": {"look_for": "Problemas.", "sources": [
    {"id": "one", "format": "feed", "url": "https://one.example/rss"},
    {"id": "two", "format": "hn", "url": "https://two.example/api"}]}}}
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Facturas a mano</title><link href="https://one.example/a"/><updated>2026-12-30T10:00:00Z</updated>
<content type="html">&lt;p&gt;Copio cada una&lt;/p&gt;</content><author><name>Fulano</name></author></entry>
<entry><title>Vieja</title><link href="https://one.example/old"/><updated>2026-01-01T00:00:00Z</updated></entry>
<entry><title>Escribe a persona@example.org</title><link href="https://one.example/p"/><updated>2026-12-30T00:00:00Z</updated></entry>
<entry><title>Sin fecha</title><link href="https://one.example/n"/></entry>
</feed>"""
RSS = b"""<rss><channel><item><title>Aviso</title><link>https://one.example/r</link>
<pubDate>Wed, 30 Dec 2026 10:00:00 GMT</pubDate><description>Texto</description></item></channel></rss>"""
HN = json.dumps({"hits": [{"objectID": "7", "title": "Ask HN: otra", "created_at": "2026-12-29T00:00:00Z",
                           "story_text": None}]}).encode()


def web(answers, sent=None, pages=None):
    """Serves the two sources and then the model, one answer for each question."""
    pages = {"https://one.example/rss": ATOM, "https://two.example/api": HN} if pages is None else pages
    replies = list(answers)

    def opener(request, timeout):
        if request.full_url in pages:
            return io.BytesIO(pages[request.full_url])
        if request.full_url.startswith("https://one.") or request.full_url.startswith("https://two."):
            raise urllib.error.URLError("closed")
        if sent is not None:
            sent.append(json.loads(request.data)["messages"][0]["content"])
        answer = replies.pop(0)
        if type(answer) is int:
            raise urllib.error.HTTPError(request.full_url, answer, "no", {}, None)
        chunk = {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}
        return io.BytesIO(b"data: " + json.dumps(chunk).encode() + b"\n\n")
    return opener


class ScoutTest(unittest.TestCase):
    def read(self, opener, seen=(), waits=None):
        return scout.read(scout.check(copy.deepcopy(REGISTER)), modelscope.load(), "negocio", 14, list(seen), TODAY,
                          opener, (waits if waits is not None else []).append)

    def test_the_real_register_and_exam_are_valid(self):
        self.assertEqual({"negocio", "dvs"}, set(scout.load()["topics"]))
        paper = read_json(scout.EXAM.read_text(encoding="utf-8"))
        self.assertIn(scout.TASK, modelscope.load()["tasks"])
        for case in paper.values():
            self.assertTrue(any(i["keep"] for i in case["items"]) and any(not i["keep"] for i in case["items"]))

    def test_link_and_date_come_from_the_source_and_private_or_old_items_stay_here(self):
        sent = []
        report, judged = self.read(web(["```\n1 | lo hace a mano\n```"], sent))
        self.assertEqual([{"date": "2026-12-30", "url": "https://one.example/a", "title": "Facturas a mano",
                           "why_model": "lo hace a mano"}], report["candidates"])
        self.assertEqual((3, 1, 2), (report["read"], report["left_out_private"], report["judged"]))
        self.assertEqual(["https://one.example/a", "https://news.ycombinator.com/item?id=7"], judged)
        for hidden in ("example.org", "Fulano", "https://"):
            self.assertNotIn(hidden, sent[0])
        self.assertEqual(["https://one.example/r"], [i["url"] for i in scout.parse("feed", RSS)])

    def test_what_was_judged_is_not_judged_again(self):
        report, judged = self.read(web([]), seen=["https://one.example/a", "https://news.ycombinator.com/item?id=7",
                                                  "https://one.example/p"])
        self.assertEqual((0, [], []), (report["read"], judged, report["candidates"]))

    def test_a_closed_source_or_a_bad_answer_is_told_and_not_marked_as_seen(self):
        report, judged = self.read(web(['99 | x', '{"n": [1]}'], pages={"https://two.example/api": HN}))
        self.assertEqual([{"source": "one", "error": "URLError"}], report["failed_sources"])
        self.assertEqual((["answer_not_as_asked"], [], 0), (report["failed_batches"], judged, report["judged"]))

    def test_the_short_limit_of_the_free_service_is_waited_out_only_twice(self):
        waits = []
        self.assertEqual(2, self.read(web([429, "NINGUNA"]), waits=waits)[0]["judged"])
        self.assertEqual([20], waits)
        waits = []
        self.assertEqual(["HTTPError"], self.read(web([429, 429, 429]), waits=waits)[0]["failed_batches"])
        self.assertEqual([20, 60], waits)

    def test_a_comment_counts_and_a_badly_formed_answer_is_asked_again_once(self):
        comment = json.dumps({"hits": [{"objectID": "8", "story_title": "Hilo", "comment_text": "<p>Pagaría</p>",
                                        "created_at": "2026-12-30T00:00:00Z"}]})
        self.assertEqual([("Hilo", "Pagaría")], [(i["title"], i["text"]) for i in scout.parse("hn", comment)])
        report = self.read(web(["No hay JSON", "2 | sí"]))[0]
        self.assertEqual((1, []), (len(report["candidates"]), report["failed_batches"]))

    def test_a_feed_that_could_blow_up_is_refused(self):
        with self.assertRaisesRegex(ValueError, "entities"):
            scout.parse("feed", b'<!DOCTYPE x [<!ENTITY a "a">]><rss/>')

    def test_the_exam_fails_a_model_that_keeps_everything_or_misses(self):
        paper = {"negocio": {"look_for": "x", "items": [
            {"keep": True, "title": "a", "text": ""}, {"keep": False, "title": "b", "text": ""}]}}
        for answer, passed in (("1 | a", True), ("1 | a\n2 | b", False), ("NINGUNA", False)):
            with self.subTest(answer=answer):
                self.assertEqual(passed, scout.exam(modelscope.load(), paper, web([answer]))["passed"])

    def test_an_unknown_topic_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(2, scout.main(["read", "nada"], web([])))


if __name__ == "__main__":
    unittest.main()
