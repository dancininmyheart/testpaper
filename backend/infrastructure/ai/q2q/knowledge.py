import hashlib
import json
from pathlib import Path
from typing import Any

from .models import KnowledgeProfile


class KnowledgeBase:
    def __init__(self, path: Path):
        content = path.read_bytes()
        self.sha256 = hashlib.sha256(content).hexdigest()
        data = json.loads(content.decode("utf-8-sig"))
        self.topics = {}
        for domain in data["domains"]:
            for subdomain in domain["subdomains"]:
                for topic in subdomain["topics"]:
                    topic_id = topic["id"]
                    if topic_id in self.topics:
                        raise ValueError(f"知识库含重复主题 {topic_id}")
                    self.topics[topic_id] = {
                        **topic, "domain": domain["name"], "subdomain": subdomain["name"]
                    }
        if not self.topics:
            raise ValueError("知识库没有可用主题")

    def summary(self) -> list[dict[str, Any]]:
        fields = ("id", "name", "grade", "domain", "subdomain")
        return [{field: topic[field] for field in fields} for topic in self.topics.values()]

    def check(self, profile: KnowledgeProfile, topic_ids: list[str]) -> list[str]:
        issues = []
        seen = set()
        for point in profile.points:
            key = (point.topic_id, point.key_point)
            if point.topic_id not in topic_ids or point.key_point not in self.topics.get(
                point.topic_id, {}
            ).get("key_points", []):
                issues.append(f"知识点引用无法核对：{point.topic_id} {point.key_point}")
            if key in seen:
                issues.append(f"知识点重复：{point.topic_id} {point.key_point}")
            seen.add(key)
        if not any(point.role == "primary" for point in profile.points):
            issues.append("未确认主考点")
        return issues
