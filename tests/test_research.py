"""检索编排的单元测试：不联网，用假的 OpenAlex 响应。"""

import unittest
import json
from urllib.error import HTTPError
from unittest.mock import patch

from research import depth, openalex, service


class DepthTests(unittest.TestCase):
    def test_deep_signal(self):
        result = depth.decide("retrieval augmented generation survey", llm=None)
        self.assertEqual(result["depth"], "deep")
        self.assertIn("survey", result["reason"])

    def test_quick_signal(self):
        result = depth.decide("找一篇最新的 diffusion policy 论文", llm=None)
        self.assertEqual(result["depth"], "quick")

    def test_override_wins(self):
        self.assertEqual(depth.decide("survey", llm=None, override="quick")["depth"], "quick")


class ServiceTests(unittest.TestCase):
    def test_duplicate_publication_urls_do_not_inflate_coverage(self):
        records=[{'work_id':'a','title':'A comprehensive survey of Vision–Language Models - Skip to main content'},
                 {'work_id':'b','title':'A comprehensive survey of Vision–Language Models'}]
        self.assertEqual(len(service._dedupe(records)),1)

    def _fake(self, responses):
        calls = []

        def fake(query, per_page=10, **kwargs):
            calls.append(query)
            return responses[min(len(calls) - 1, len(responses) - 1)]

        return fake, calls

    def test_dedupes_and_stops_without_new_results(self):
        fake, calls = self._fake([
            {"total": 100, "results": [{"work_id": "W1", "title": "A", "cited_by": 5},
                                       {"work_id": "W2", "title": "B", "cited_by": 1}]},
            {"total": 100, "results": [{"work_id": "W1", "title": "A", "cited_by": 5}]},
        ])
        with patch.object(service.provider, "search", fake):
            out = service.run("x survey", depth="deep", max_queries=3)
        self.assertEqual(out["stop_reason"], "no_new")
        self.assertEqual(len(out["results"]), 2)
        self.assertEqual(len(calls), 2)

    def test_quick_runs_one_query(self):
        fake, calls = self._fake([{"total": 10, "results": [
            {"work_id": "W1", "title": "A", "cited_by": 3}]}])
        with patch.object(service.provider, "search", fake):
            out = service.run("latest paper", depth="quick")
        self.assertEqual(len(calls), 1)
        self.assertEqual(out["budget"]["queries"], 1)
        self.assertEqual(out["depth"], "quick")

    def test_search_error_is_reported_not_raised(self):
        def boom(query, per_page=10, **kwargs):
            raise RuntimeError("network down")

        with patch.object(service.provider, "search", boom):
            out = service.run("x", depth="quick")
        self.assertEqual(out["stop_reason"], "search_error")
        self.assertEqual(out["results"], [])

    def test_later_rate_limit_preserves_successful_results_and_structured_reason(self):
        first={"total":100,"results":[{"work_id":f"W{i}","title":f"Paper {i}"} for i in range(10)]}
        limited=openalex.OpenAlexError('rate limit',code='rate_limited',http_status=429,retry_after=20,attempts=2)
        with patch.object(service.provider,'search',side_effect=[first,limited]):
            out=service.run('protein tokenization survey',depth='deep')
        self.assertEqual(len(out['results']),10)
        self.assertEqual(out['error']['code'],'rate_limited')
        self.assertEqual(out['error']['http_status'],429)
        self.assertEqual(out['budget']['http_attempts'],3)
        self.assertTrue(out['partial_results'])
        self.assertEqual(out['stop_reason'],'search_error')


class OpenAlexRateLimitTests(unittest.TestCase):
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self): return json.dumps({'meta':{'count':1},'results':[{'id':'https://openalex.org/W1','title':'Paper'}]}).encode()

    def setUp(self):
        self.patches=[patch.object(openalex,'_COOLDOWN_UNTIL',0.),patch.object(openalex,'_LAST_START',0.),
                      patch.object(openalex,'MIN_INTERVAL',0.),patch.object(openalex.time,'sleep')]
        for p in self.patches:p.start();self.addCleanup(p.stop)

    def error(self,wait='0'):
        return HTTPError('https://api.openalex.org/works',429,'Too Many Requests',{'Retry-After':wait},None)

    def test_brief_429_retries_once_then_returns_real_result(self):
        with patch.object(openalex._OPENER,'open',side_effect=[self.error(),self.Response()]) as request:
            result=openalex.search('protein tokenization')
        self.assertEqual(request.call_count,2)
        self.assertEqual(result['attempts'],2)
        self.assertEqual(result['results'][0]['work_id'],'W1')

    def test_repeated_429_stops_after_two_actual_attempts(self):
        with patch.object(openalex._OPENER,'open',side_effect=[self.error(),self.error()]) as request:
            with self.assertRaises(openalex.OpenAlexError) as caught:openalex.search('protein tokenization')
        self.assertEqual(request.call_count,2)
        self.assertEqual(caught.exception.code,'rate_limited')
        self.assertEqual(caught.exception.attempts,2)

    def test_long_retry_after_stops_and_blocks_immediate_repeat(self):
        with patch.object(openalex._OPENER,'open',side_effect=self.error('60')) as request:
            with self.assertRaises(openalex.OpenAlexError):openalex.search('first')
            with self.assertRaises(openalex.OpenAlexError) as caught:openalex.search('second')
        self.assertEqual(request.call_count,1)
        self.assertEqual(caught.exception.attempts,0)
        self.assertGreater(caught.exception.retry_after,50)

    def test_request_spacing_is_shared_across_operations(self):
        with patch.object(openalex,'MIN_INTERVAL',1.1),patch.object(openalex,'_LAST_START',99.6),\
             patch.object(openalex.time,'monotonic',return_value=100.),\
             patch.object(openalex._OPENER,'open',return_value=self.Response()):
            openalex.search('first')
        self.assertAlmostEqual(openalex.time.sleep.call_args[0][0],.7)


if __name__ == "__main__":
    unittest.main()
