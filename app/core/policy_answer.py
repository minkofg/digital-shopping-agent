"""用检索到的政策原文回答已识别的主题，不生成资料外的事实。"""

from copy import deepcopy

from app.retrieval.evidence import validate_citations
from app.tools.policies import load_policies, policy_passages, policy_text


def answer_policy(question, retriever, *, topics, policies=None):
    """基于上层识别出的政策主题检索原文并生成带引用的回答。"""
    policies = load_policies() if policies is None else policies
    requested = list(dict.fromkeys(topics))
    retrieval = retriever.search(question, top_k=4, kind="policy")
    hits = retrieval["hits"]
    known_passages = {}
    for policy in policies:
        for topic, quote in policy_passages(policy).items():
            if not topic.endswith("_scope"):
                known_passages[topic] = (policy, quote)

    citations, answered, uncovered = [], [], []
    for topic in requested:
        passage = known_passages.get(topic)
        if passage is None:
            uncovered.append(topic)
            continue
        policy, quote = passage
        document_id = f"policy:{policy['id']}"
        source = {"path": "data/policies.json", "record_id": policy["id"]}
        # 不用新版规则配旧检索资料，也不接受只有标题相同的资料。
        document = next((hit for hit in hits if hit["id"] == document_id
                         and hit["kind"] == "policy"
                         and hit["source"] == source
                         and hit["text"] == policy_text(policy)), None)
        if document is None:
            uncovered.append(topic)
            continue
        citation = {"document_id": document_id, "source": deepcopy(source),
                    "quote": quote, "topic": topic}
        if validate_citations([citation], hits):
            uncovered.append(topic)
            continue
        citations.append(citation)
        answered.append(topic)

    status = "answered" if answered and not uncovered else "partial" if answered else "insufficient"
    lines = [f"{index}. {citation['quote']} [{citation['source']['record_id']}]"
             for index, citation in enumerate(citations, 1)]
    if status != "answered":
        lines.append("现有资料不足以回答全部问题，请补充政策资料或联系商店核实。")
    return {"kind": "policy_answer", "status": status, "reply": "\n".join(lines),
            "answered_topics": answered, "uncovered_topics": uncovered,
            "citations": citations, "retrieval_mode": retrieval["mode"],
            "warnings": list(retrieval["warnings"])}
