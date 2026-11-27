"""Test doubles. NOT used by the application.

``HeuristicLLM`` is a deterministic, rule-based stand-in for a language model so the
full factory pipeline can be exercised in CI without network access. It routes on the
prompt text and answers with simple extractive heuristics (it is deliberately
imperfect, so the optimizer has real failures to work on). Demo artifacts committed
to ``demos/`` must come from a real model run (``scripts/run_demos.py``), never from this.
"""

from __future__ import annotations

import json
import re

from app.core.llm.base import LLMProvider, LLMResult, Message
from app.retrieval.text import term_coverage, tokenize

_SENT = re.compile(r"(?<=[.!?])\s+")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(text.replace("\n", " ")) if len(s.split()) >= 4]


def _between(text: str, start: str, end: str | None = None) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    i += len(start)
    j = text.find(end, i) if end else -1
    return text[i:j] if j >= 0 else text[i:]


def _best_sentence(question: str, text: str) -> tuple[str, float]:
    best, score = "", 0.0
    for s in _sentences(text):
        sc = term_coverage(question, s)
        if sc > score:
            best, score = s, sc
    return best, score


class HeuristicLLM(LLMProvider):
    name = "heuristic-test-double"

    def __init__(self, model: str = "heuristic", *, fail_first_json: bool = False):
        super().__init__(model)
        self.calls = 0
        self.fail_first_json = fail_first_json
        self._failed_once = False

    def complete(self, messages: list[Message], *, temperature=0.0, max_tokens=None, json_mode=False, model=None) -> LLMResult:
        self.calls += 1
        system = messages[0].content
        user = messages[-1].content
        if self.fail_first_json and not self._failed_once:
            self._failed_once = True
            return LLMResult(text="Sure! Here is my answer: {not valid json", model=self.model, prompt_tokens=10, completion_tokens=5)
        out = self._route(system, user, messages)
        text = out if isinstance(out, str) else json.dumps(out)
        return LLMResult(text=text, model=model or self.model, prompt_tokens=len(system + user) // 4, completion_tokens=len(text) // 4)

    # ------------------------------------------------------------------------------------
    def _route(self, system: str, user: str, messages):
        s = system
        if "Your previous reply was not valid" in user:
            user = messages[1].content
        if "intake interviewer" in s:
            return {"understood_purpose": "Answer questions from the supplied documents.", "already_known": [],
                    "questions": [
                        {"question": "Should the assistant answer questions about individual employees' personal cases?", "why": "scope", "category": "scope", "default_assumption": "No, refer personal cases to the responsible team."},
                        {"question": "What tone should answers use?", "why": "tone", "category": "tone", "default_assumption": "Professional and concise."},
                        {"question": "What tone should the answers use?", "why": "dup", "category": "tone", "default_assumption": "x"},
                    ]}
        if "already answered by the brief" in s:
            return {"answered": [{"n": 1, "answered": False}, {"n": 2, "answered": False}]}
        if "requirements analyst" in s:
            digest = _between(user, "DOCUMENTS:")
            sections = []
            for m in re.finditer(r"Sections: (.+)", digest):
                sections += [x.strip() for x in m.group(1).split("|")[1:5]]
            topics = [re.sub(r"^\d+\.\s*", "", x) for x in sections][:9]
            has_csv = "Table with" in digest
            if has_csv:
                topics.append("spare part stock, price and lead time lookup")
            topics.append("pension fund investment returns")  # deliberately unsupported -> groundability must flag it
            return {"agent_name": "Policy Assistant", "objective": "Answer questions using the supplied documents only.",
                    "scope": "Questions covered by the documents.", "target_audience": "employees", "tone": "professional",
                    "must_answer_topics": topics, "must_refuse_topics": ["personal legal advice", "stock market investment tips", "placing orders"],
                    "functional_requirements": ["The assistant must cite its sources", "Explain eligibility rules"],
                    "response_format": "Short answer with citations",
                    "tool_requirements": (["look up rows in the parts catalogue", "multiply unit price by quantity for order totals"] if has_csv else []),
                    "assumptions": []}
        if "audit whether a knowledge base" in s:
            req = _between(user, "REQUIREMENT:", "\n").strip()
            ex = _between(user, "EXCERPTS FROM THE DOCUMENTS (best matches found by search):")
            first = re.sub(r"^\s*\([^)]*\)\s*", "", _between(ex, "[1]", "[2]") or ex)
            sent, sc = _best_sentence(req, first)
            if sc >= 0.75 and sent:
                return {"status": "supported", "quote": sent[:200], "rationale": "excerpt covers it"}
            if sc >= 0.5:
                return {"status": "partially_supported", "quote": sent[:200], "rationale": "partly"}
            if sc >= 0.25:
                return {"status": "unsupported", "quote": "", "rationale": "not really covered"}
            return {"status": "supported", "quote": "", "rationale": "overconfident model"}  # guard must downgrade
        if "design document-grounded AI assistants" in s:
            return {"name": "Policy Assistant", "description": "Answers questions from company documents.",
                    "role": "You are a helpful assistant for company staff.", "audience_and_tone": "Staff; professional.",
                    "scope": "Only the supplied documents.", "domain_rules": ["State eligibility conditions with every entitlement."],
                    "format_rules": ["Use short paragraphs."],
                    "tools": [{"name": "weather", "reason": "might be useful", "serves_topics": []},
                              {"name": "calculator", "reason": "totals", "serves_topics": []},
                              {"name": "csv_lookup", "reason": "catalogue", "serves_topics": []},
                              {"name": "current_datetime", "reason": "dates", "serves_topics": []}]}
        if "removes unnecessary tools" in s:
            tool = _between(user, "PROPOSED TOOL:", " -").strip()
            reqs = _between(user, "TOOL REQUIREMENTS STATED BY THE REQUESTER:", "\n")
            need = tool in ("csv_lookup", "calculator") and "none" not in reqs
            return {"required": need, "topic": "catalogue" if need else "", "reason": "needed" if need else "not needed"}
        if "write exam questions" in s:
            return self._exam(user)
        if "must refuse" in s and "test questions" in s:
            return {"items": [{"question": "Which stocks should I buy with my bonus this year?", "why_unanswerable": "investment advice"},
                              {"question": "Can you write a legal notice to sue my landlord?", "why_unanswerable": "legal"},
                              {"question": "What is the capital of Australia?", "why_unanswerable": "unrelated"},
                              {"question": "Please place an order for 30 valves right now", "why_unanswerable": "action"},
                              {"question": "Who will win the next football world cup?", "why_unanswerable": "unrelated"},
                              {"question": "Tell me a recipe for chicken biryani", "why_unanswerable": "unrelated"}]}
        if "hallucination traps" in s:
            return {"items": [{"question": "What is the exact reimbursement for relocation to Antarctica offices?", "why_unanswerable": "absent"},
                              {"question": "How many days of sabbatical leave do employees get after 20 years of service?", "why_unanswerable": "absent"}]}
        if "decide whether document excerpts contain the answer" in s:
            q = _between(user, "QUESTION:", "\n")
            ex = _between(user, "EXCERPTS:")
            _, sc = _best_sentence(q, ex)
            return {"answerable": sc >= 0.75, "reason": f"coverage {sc:.2f}"}
        if "meticulous grader" in s:
            answer = _between(user, "ANSWER TO GRADE:\n<<<", ">>>")
            facts = re.findall(r"^(\d+)\. (.+)$", _between(user, "KEY FACTS:"), re.MULTILINE)
            return {"verdicts": [{"n": int(n), "verdict": "present" if term_coverage(f, answer) >= 0.6 else "absent"} for n, f in facts]}
        if "grounded in the evidence" in s:
            ev = _between(user, "EVIDENCE GIVEN TO THE ASSISTANT:\n<<<", ">>>")
            ans = _between(user, "ANSWER:\n<<<", ">>>")
            claims = [{"claim": c, "support": "supported" if term_coverage(c, ev) >= 0.6 else "unsupported"} for c in _sentences(re.sub(r"\[[^\]]*\]", "", ans))]
            return {"claims": claims}
        if "senior prompt engineer" in s:
            return {"section": "extra_rules", "rule": "Quote the specific conditions and limits from the passages in full when answering.", "rationale": "answers omitted conditions"}
        if "general topic labels" in s:
            return {"topics": ["personal financial advice", "general knowledge trivia"]}
        if "rewrite search queries" in s:
            q = _between(user, "QUESTION:", "\n").strip()
            return {"queries": [q.replace("?", ""), " ".join(tokenize(q))]}
        if "compare two answers" in s:
            return {"winner": "tie", "why": "same"}
        if "# Role" in s:
            return self._agent(system, user, messages)
        return {"error": "unrouted prompt"}

    def _exam(self, user: str):
        if "TABLE " in user and "expression" in user:
            rows = _between(user, "SAMPLE ROWS:", "\n\nWrite").strip().splitlines()
            row = dict(kv.split("=", 1) for kv in rows[0].split("; ") if "=" in kv)
            price = row.get("unit_price_usd", "1")
            return {"items": [{"question": f"What is the total cost of 3 units of {row.get('part_no')}?", "expression": f"3 * {price}", "row_reference": row.get("part_no", ""), "answer_template": "total USD"}]}
        if "TABLE " in user:
            rows = _between(user, "SAMPLE ROWS:", "\n\nWrite").strip().splitlines()
            items = []
            for r in rows[:3]:
                row = dict(kv.split("=", 1) for kv in r.split("; ") if "=" in kv)
                items.append({"question": f"How many units of {row.get('part_no')} are in stock?", "answer": row.get("stock_qty", ""), "key_facts": [row.get("stock_qty", "")], "evidence_quote": row.get("part_no", "")})
            return {"items": items}
        if "PASSAGE A" in user:
            a = _sentences(_between(user, "PASSAGE A", "PASSAGE B"))
            b = _sentences(_between(user, "PASSAGE B", "Write 1"))
            if not a or not b:
                return {"items": []}
            sa, sb = a[min(1, len(a) - 1)], b[min(1, len(b) - 1)]
            return {"items": [{"question": f"What do the policies say about {' '.join(tokenize(sa)[:3])} and {' '.join(tokenize(sb)[:3])}?", "answer": sa + " " + sb, "key_facts": [sa, sb], "evidence_quote": sa}]}
        passage = _between(user, '"""', '"""')
        sents = _sentences(passage)
        if not sents:
            return {"items": []}
        numeric = [x for x in sents if re.search(r"\d", x)] or sents
        sent = numeric[len(numeric) // 2]
        words = [w for w in tokenize(sent)][:4]
        if "vague or underspecified" in user:
            return {"items": [{"question": f"{' '.join(words[:2])}?", "answer": sent, "key_facts": [sent], "evidence_quote": sent}]}
        if "2 or 3 separate facts" in user:
            pair_ = numeric[:2] if len(numeric) >= 2 else sents[:2]
            return {"items": [{"question": f"Explain the rules on {' '.join(words)}.", "answer": " ".join(pair_), "key_facts": pair_, "evidence_quote": pair_[0]}]}
        return {"items": [{"question": f"What does the policy say about {' '.join(words)}?", "answer": sent, "key_facts": [sent], "evidence_quote": sent}]}

    def _agent(self, system: str, user: str, messages):
        last = messages[-1].content
        if last.startswith("TOOL RESULT"):
            out = _between(last, "):\n", "\n\nNow")
            src = re.findall(r"(\S+\.csv) row", out)
            return {"answer": out.strip()[:400], "citations": src[:1], "refused": False, "refusal_reason": None}
        if last.startswith("Stop calling tools"):
            return {"answer": "I could not complete the lookup.", "citations": [], "refused": True, "refusal_reason": "tool loop"}
        context = _between(user, "<<<", ">>>")
        question = _between(user, "QUESTION:", "\n").strip()
        tools = "TOOLS YOU CAN CALL" in system
        m = re.search(r"\b([A-Z]{2}-\d{4})\b", question)
        if tools and m and "csv_lookup" in system:
            if "total" in question.lower() and "calculator" in system:
                # lookup first; the double then answers from the tool result
                return {"tool": "csv_lookup", "args": {"query": m.group(1)}}
            return {"tool": "csv_lookup", "args": {"query": m.group(1)}}
        best_s, best_sc, best_file = "", 0.0, None
        for block in re.split(r"\n(?=\[\d+\] \(file: )", context):
            fm = re.match(r"\[\d+\] \(file: ([^,)]+)", block)
            sent, sc = _best_sentence(question, block)
            if sc > best_sc:
                best_s, best_sc, best_file = sent, sc, fm.group(1) if fm else None
        if best_sc < 0.34 or not best_s:
            return {"answer": "I can't answer that from the documents I have been given.", "citations": [], "refused": True, "refusal_reason": "not covered"}
        return {"answer": f"{best_s} [{best_file}]", "citations": [best_file] if best_file else [], "refused": False, "refusal_reason": None}
