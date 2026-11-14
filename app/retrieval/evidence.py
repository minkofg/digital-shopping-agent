"""校验政策回答中的引用原文与来源是否均来自本次检索结果。"""


def validate_citations(citations, documents):
    by_id = {document["id"]: document for document in documents}
    errors = []
    for citation in citations:
        document = by_id.get(citation.get("document_id"))
        if document is None:
            errors.append("引用资料未出现在本次检索结果中")
            continue
        if citation.get("source") != document.get("source"):
            errors.append("引用来源与检索资料不一致")
        quote = citation.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in document["text"]:
            errors.append("引用原文为空或不在检索资料中")
    return errors
