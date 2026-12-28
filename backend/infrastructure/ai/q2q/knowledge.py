import hashlib
import json
from pathlib import Path
from typing import Any

from .models import KnowledgeProfile


def _grade_terms(grade: str) -> set[int]:
    if grade == "七年级~九年级":
        return set(range(1, 7))
    terms = set()
    for part in grade.split("/"):
        part = part.strip()
        first = {"七年级": 1, "八年级": 3, "九年级": 5}.get(part[:3])
        if first is None or part[3:] not in ("", "上", "下"):
            return set()
        if part[3:] != "下":
            terms.add(first)
        if part[3:] != "上":
            terms.add(first + 1)
    return terms


class KnowledgeBase:
    def __init__(self, path: Path):
        content = path.read_bytes()
        self.sha256 = hashlib.sha256(content).hexdigest()
        data = json.loads(content.decode("utf-8-sig"))
        self.topics = {}
        self.point_ids = {}
        for domain in data["domains"]:
            for subdomain in domain["subdomains"]:
                for topic in subdomain["topics"]:
                    topic_id = topic["id"]
                    if topic_id in self.topics:
                        raise ValueError(f"知识库含重复主题 {topic_id}")
                    self.topics[topic_id] = {
                        **topic, "domain": domain["name"], "subdomain": subdomain["name"]
                    }
                    for i, key in enumerate(topic["key_points"], 1):
                        if (topic_id, key) in self.point_ids:
                            raise ValueError(f"知识库含重复考点 {topic_id} {key}")
                        self.point_ids[topic_id, key] = f"{topic_id}-{i}"
        if not self.topics:
            raise ValueError("知识库没有可用主题")

    def summary(self) -> list[dict[str, Any]]:
        fields = ("id", "name", "grade", "domain", "subdomain")
        return [{field: topic[field] for field in fields} for topic in self.topics.values()]

    def candidate_points(self, profile: KnowledgeProfile) -> list[dict]:
        terms = {tid: _grade_terms(topic["grade"]) for tid, topic in self.topics.items()}
        # 主考点和必要次考点共同决定原题最早适用的学期。
        limit = max((min(terms[p.topic_id], default=0) for p in profile.points), default=0)
        original = {p.point_id for p in profile.points}
        candidates = []
        for topic_id, topic in self.topics.items():
            if not terms[topic_id] or max(terms[topic_id]) > limit:
                continue
            supports = []
            for point in profile.points:
                source = self.topics[point.topic_id]
                if (point.role == "primary" and terms[point.topic_id]
                        and source["domain"] == topic["domain"]
                        and source["subdomain"] == topic["subdomain"]):
                    supports.append({"topic_id": point.topic_id, "point_id": point.point_id,
                                     "key_point": point.key_point})
            if supports:
                for key in topic["key_points"]:
                    point_id = self.point_ids[topic_id, key]
                    if point_id not in original:
                        candidates.append(dict(topic_id=topic_id, point_id=point_id, key_point=key, supports=supports,
                                               domain=topic["domain"], subdomain=topic["subdomain"],
                                               grade=topic["grade"]))
        return candidates

    def check(self, profile: KnowledgeProfile, topic_ids: list[str]) -> list[str]:
        issues = []
        seen = set()
        for point in profile.points:
            key = self.point_ids.get((point.topic_id, point.key_point))
            if point.topic_id not in topic_ids or key is None or point.point_id not in (None, key):
                issues.append(f"知识点引用无法核对：{point.topic_id} {point.key_point}")
                continue
            point.point_id = key
            if key in seen:
                issues.append(f"知识点重复：{point.topic_id} {point.key_point}")
            seen.add(key)
        if not any(point.role == "primary" for point in profile.points):
            issues.append("未确认主考点")
        return issues
