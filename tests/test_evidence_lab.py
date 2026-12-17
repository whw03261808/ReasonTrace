"""ReasonTrace 自动化自检。

运行：python -m unittest discover -s tests -v
断言只检查本原型已实现的数据流与分支，不代表开放域事实准确率。
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evidence_lab.engine import Engine, _negation_count, _numbers  # noqa: E402
from server import make_server  # noqa: E402


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = Engine()
        cls.samples = cls.engine.data["samples"]
        cls.main_ids = [d.raw["id"] for d in cls.engine.docs if d.raw["id"] not in {"course_notice", "library_notice", "gpu_notice", "citation_style"}]

    def test_expected_document_for_rag_question(self):
        """RAG 问题应召回检索增强文档"""
        result = self.engine.review(self.samples[0]["question"])
        self.assertEqual(result["retrieval"]["results"][0]["id"], "rag")
        self.assertTrue(result["retrieval"]["accepted"])

    def test_expected_document_for_chain_of_thought_question(self):
        """思维链问题应召回忠实性边界文档"""
        result = self.engine.review(self.samples[1]["question"])
        self.assertEqual(result["retrieval"]["results"][0]["id"], "cot")
        self.assertGreaterEqual(result["retrieval"]["top_score"], self.engine.threshold)

    def test_expected_document_for_multihop_question(self):
        """多跳问题应召回交错检索与图结构文档"""
        result = self.engine.review(self.samples[2]["question"])
        self.assertEqual(result["retrieval"]["results"][0]["id"], "multihop")
        self.assertTrue(result["retrieval"]["accepted"])

    def test_unrelated_question_is_abstained(self):
        """知识库外问题应低于阈值并拒答"""
        result = self.engine.review("火星上的量子编织机保修几年？")
        self.assertFalse(result["retrieval"]["accepted"])
        self.assertLess(result["retrieval"]["top_score"], self.engine.threshold)
        self.assertEqual(result["audit"]["action"], "abstain")

    def test_abstention_has_no_draft_or_fabricated_evidence(self):
        """拒答分支不生成草稿、不附虚假证据标识"""
        result = self.engine.review(self.samples[3]["question"])
        self.assertEqual(result["audit"]["action"], "abstain")
        self.assertEqual(result["draft"], "")
        self.assertEqual(result["provenance"]["evidence_id"], None)
        self.assertFalse(result["provenance"]["llm_called"])
        self.assertIn("未找到足够相关的证据", result["correction"])

    def test_original_extractive_draft_passes_candidate_check(self):
        """原文摘录在四组示例中均不触发规则风险"""
        for sample in self.samples[:3]:
            result = self.engine.review(sample["question"], perturbation="original")
            self.assertEqual(result["audit"]["action"], "accept", sample["label"])
            self.assertEqual(result["audit"]["risk_claims"], 0)
            self.assertEqual(result["draft"], result["correction"])

    def test_numeric_injection_is_detected(self):
        """植入证据外数字 9999 应触发数字风险"""
        result = self.engine.review(self.samples[0]["question"], perturbation="number")
        self.assertEqual(result["audit"]["action"], "repair")
        flagged = [claim for claim in result["audit"]["claims"] if claim["numbers"]["status"] == "risk"]
        self.assertEqual(len(flagged), 1)
        self.assertIn("9999", flagged[0]["numbers"]["unexpected"])

    def test_negation_flip_is_detected(self):
        """反转核心谓语的否定极性应触发否定风险"""
        result = self.engine.review(self.samples[0]["question"], perturbation="negate")
        self.assertEqual(result["audit"]["action"], "repair")
        self.assertTrue(any(claim["polarity"]["status"] == "risk" for claim in result["audit"]["claims"]))

    def test_offtopic_sentence_is_detected(self):
        """混入校园通知句应触发主题支持风险"""
        result = self.engine.review(self.samples[2]["question"], perturbation="offtopic")
        self.assertEqual(result["audit"]["action"], "repair")
        last = result["audit"]["claims"][-1]
        self.assertEqual(last["status"], "risk")
        self.assertEqual(last["topic"]["status"], "risk")

    def test_repair_falls_back_to_top_evidence(self):
        """修正输出必须回退为 Top-1 证据原文而非生成式改写"""
        result = self.engine.review(self.samples[0]["question"], perturbation="number")
        top = result["retrieval"]["results"][0]
        self.assertEqual(result["correction"], top["text"])
        self.assertEqual(result["correction"], self.engine.by_id[top["id"]].raw["text"])
        self.assertEqual(result["provenance"]["generator"], "extractive-only")
        self.assertFalse(result["provenance"]["llm_called"])

    def test_full_controlled_matrix_over_main_notes(self):
        """14 篇主题笔记：原文全通过，三类扰动全拦截"""
        self.assertEqual(len(self.main_ids), 14)
        for doc_id in self.main_ids:
            for mode in ("original", "number", "negate", "offtopic"):
                action = self.engine.audit(self.engine.make_draft(doc_id, mode), doc_id)["action"]
                self.assertEqual(action, "accept" if mode == "original" else "repair", f"{doc_id}/{mode}")

    def test_manual_draft_can_be_reviewed(self):
        """人工编辑草稿也会走同一套审校规则"""
        result = self.engine.review(self.samples[0]["question"], draft="该结论已被 1234 项研究证实。")
        self.assertEqual(result["provenance"]["draft_mode"], "manual")
        self.assertEqual(result["audit"]["action"], "repair")
        self.assertIn("1234", result["audit"]["issues"][0])

    def test_evidence_numbers_are_not_false_alarms(self):
        """证据中已有的数字不应误报"""
        self.assertEqual(_numbers("BM25 的扩展包括 BM25F 与 BM25+。"), {"25"})
        audit = self.engine.audit("BM25等稀疏检索依赖词项匹配，重排器再对候选片段进行精细打分。", "retrieval")
        self.assertEqual(audit["action"], "accept")

    def test_negation_count_handles_compound_cues(self):
        """否定检查区分复合线索与单字线索"""
        self.assertEqual(_negation_count("该机制不能保证证据忠实。"), 1)
        self.assertEqual(_negation_count("该机制可以降低部分事实性错误，但不能保证证据忠实。"), 1)
        self.assertEqual(_negation_count("该机制可以提高准确率。"), 0)

    def test_retrieval_and_review_are_deterministic(self):
        """同一输入的排序与审校结论应完全可复现"""
        question = self.samples[1]["question"]
        self.assertEqual(self.engine.retrieve(question), self.engine.retrieve(question))
        self.assertEqual(self.engine.review(question, perturbation="negate"), self.engine.review(question, perturbation="negate"))

    def test_invalid_inputs_are_rejected(self):
        """非法输入应在边界处被拒绝"""
        with self.assertRaises(ValueError):
            self.engine.review("")
        with self.assertRaises(ValueError):
            self.engine.review("问" * 301)
        with self.assertRaises(ValueError):
            self.engine.review(self.samples[0]["question"], perturbation="ignore-rules")
        with self.assertRaises(ValueError):
            self.engine.review(self.samples[0]["question"], draft="草稿" * 800)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = make_server("127.0.0.1", 0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def get(self, path):
        with urlopen(self.base + path, timeout=5) as response:
            return response.status, response.headers, response.read()

    def post(self, payload, headers=None):
        request_headers = {"Content-Type": "application/json"}
        if headers is not None:
            request_headers = headers
        request = Request(self.base + "/api/review", json.dumps(payload).encode("utf-8"), request_headers)
        with urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())

    def test_health_and_home_are_served(self):
        """健康检查与静态首页可访问"""
        status, _, raw = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["status"], "ok")
        status, headers, raw = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("思证 ReasonTrace", raw.decode("utf-8"))
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])

    def test_static_assets_are_local(self):
        """CSS 与 JS 资产均由本地服务提供"""
        for path in ("/static/style.css", "/static/app.js"):
            status, headers, raw = self.get(path)
            self.assertEqual(status, 200)
            self.assertGreater(len(raw), 500)
            self.assertIn("utf-8", headers["Content-Type"])

    def test_review_api_returns_claim_level_result(self):
        """审校 API 返回证据、草稿与逐句结果"""
        question = Engine().data["samples"][0]["question"]
        status, data = self.post({"question": question, "perturbation": "original"})
        self.assertEqual(status, 200)
        self.assertTrue(data["retrieval"]["accepted"])
        self.assertEqual(data["audit"]["action"], "accept")
        self.assertEqual(len(data["audit"]["claims"]), 3)
        self.assertFalse(data["provenance"]["llm_called"])

    def test_review_api_exposes_perturbed_risk(self):
        """审校 API 对数字扰动返回可定位的风险句子"""
        question = Engine().data["samples"][0]["question"]
        status, data = self.post({"question": question, "perturbation": "number"})
        self.assertEqual(status, 200)
        self.assertEqual(data["audit"]["action"], "repair")
        self.assertEqual(data["audit"]["claims"][-1]["numbers"]["unexpected"], ["9999"])

    def test_review_api_abstains_out_of_domain(self):
        """审校 API 对知识库外问题走拒答分支"""
        status, data = self.post({"question": "火星上的量子编织机保修几年？"})
        self.assertEqual(status, 200)
        self.assertEqual(data["audit"]["action"], "abstain")
        self.assertFalse(data["retrieval"]["accepted"])

    def test_invalid_http_requests_get_4xx(self):
        """错误来源、媒体类型与请求体得到 4xx 响应"""
        with self.assertRaises(HTTPError) as ctx:
            self.post({"question": "测试"}, headers={"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(ctx.exception.code, 403)
        with self.assertRaises(HTTPError) as ctx:
            urlopen(Request(self.base + "/api/review", b"{}", {"Content-Type": "text/plain"}), timeout=5)
        self.assertEqual(ctx.exception.code, 415)
        with self.assertRaises(HTTPError) as ctx:
            self.post({"question": ""})
        self.assertEqual(ctx.exception.code, 400)
        with self.assertRaises(HTTPError) as ctx:
            self.get("/static/../server.py")
        self.assertEqual(ctx.exception.code, 404)

    def test_selfcheck_endpoint_is_readable(self):
        """自检接口返回结构化记录"""
        status, _, raw = self.get("/api/selfcheck")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertIn(data["status"], {"passed", "failed", "not_run"})
        self.assertIsInstance(data["cases"], list)


if __name__ == "__main__":
    unittest.main(verbosity=2)
