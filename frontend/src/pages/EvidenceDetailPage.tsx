import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { getEvidenceDetail, type EvidenceDetail } from "../api/projects";
import MathText from "../components/MathText";

export default function EvidenceDetailPage() {
  const { revisionId } = useParams<{ revisionId: string }>();
  const navigate = useNavigate();
  const [evidence, setEvidence] = useState<EvidenceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!revisionId) return;

    setLoading(true);
    setError(null);

    getEvidenceDetail(parseInt(revisionId, 10))
      .then((data) => {
        setEvidence(data);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message || "加载证据详情失败");
        setLoading(false);
      });
  }, [revisionId]);

  if (loading) {
    return (
      <div style={{ padding: "2rem", textAlign: "center" }}>
        <p>加载中...</p>
      </div>
    );
  }

  if (error) {
    return (
      <div style={{ padding: "2rem" }}>
        <p style={{ color: "#e74c3c" }}>错误: {error}</p>
        <button onClick={() => navigate(-1)} style={{ marginTop: "1rem" }}>
          返回
        </button>
      </div>
    );
  }

  if (!evidence) {
    return (
      <div style={{ padding: "2rem" }}>
        <p>未找到证据</p>
        <button onClick={() => navigate(-1)} style={{ marginTop: "1rem" }}>
          返回
        </button>
      </div>
    );
  }

  const totalScore = evidence.evidence_rows.reduce(
    (sum, row) => sum + (row.student_score || 0),
    0
  );
  const maxScore = evidence.evidence_rows.reduce(
    (sum, row) => sum + (row.max_score || 0),
    0
  );
  const scoreRate = maxScore > 0 ? (totalScore / maxScore) * 100 : 0;

  return (
    <div style={{ padding: "2rem", maxWidth: "1200px", margin: "0 auto" }}>
      {/* Header */}
      <div style={{ marginBottom: "2rem", display: "flex", alignItems: "center", gap: "1rem" }}>
        <button
          onClick={() => navigate(-1)}
          style={{
            padding: "0.5rem 1rem",
            background: "#6c757d",
            color: "white",
            border: "none",
            borderRadius: "4px",
            cursor: "pointer",
          }}
        >
          ← 返回
        </button>
        <h1 style={{ margin: 0 }}>审核证据详情</h1>
      </div>

      {/* Student Info Card */}
      <div
        style={{
          background: "#f8f9fa",
          border: "1px solid #dee2e6",
          borderRadius: "8px",
          padding: "1.5rem",
          marginBottom: "2rem",
        }}
      >
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "1rem" }}>
          <div>
            <div style={{ fontSize: "0.875rem", color: "#6c757d", marginBottom: "0.25rem" }}>
              学生 ID
            </div>
            <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
              {evidence.student_id}
            </div>
          </div>
          <div>
            <div style={{ fontSize: "0.875rem", color: "#6c757d", marginBottom: "0.25rem" }}>
              Revision ID
            </div>
            <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
              #{evidence.revision_id}
            </div>
          </div>
          <div>
            <div style={{ fontSize: "0.875rem", color: "#6c757d", marginBottom: "0.25rem" }}>
              得分
            </div>
            <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
              {totalScore.toFixed(1)} / {maxScore.toFixed(1)}
            </div>
          </div>
          <div>
            <div style={{ fontSize: "0.875rem", color: "#6c757d", marginBottom: "0.25rem" }}>
              得分率
            </div>
            <div
              style={{
                fontSize: "1.125rem",
                fontWeight: "600",
                color:
                  scoreRate >= 80 ? "#28a745" : scoreRate >= 60 ? "#ffc107" : "#dc3545",
              }}
            >
              {scoreRate.toFixed(1)}%
            </div>
          </div>
        </div>

        {evidence.reviewed_at && (
          <div style={{ marginTop: "1rem", fontSize: "0.875rem", color: "#6c757d" }}>
            审核时间: {new Date(evidence.reviewed_at).toLocaleString("zh-CN")}
          </div>
        )}
      </div>

      {/* Learning Context (if available) */}
      {evidence.learning_context && (
        <div
          style={{
            background: "#e7f3ff",
            border: "1px solid #b3d9ff",
            borderRadius: "8px",
            padding: "1.5rem",
            marginBottom: "2rem",
          }}
        >
          <h3 style={{ margin: "0 0 1rem 0" }}>学习上下文</h3>
          <pre
            style={{
              background: "white",
              padding: "1rem",
              borderRadius: "4px",
              overflow: "auto",
              fontSize: "0.875rem",
              margin: 0,
            }}
          >
            {JSON.stringify(evidence.learning_context, null, 2)}
          </pre>
        </div>
      )}

      {/* Evidence Rows */}
      <h2 style={{ marginBottom: "1rem" }}>答题详情</h2>
      <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
        {evidence.evidence_rows.map((row, index) => (
          <div
            key={index}
            style={{
              background: "white",
              border: "1px solid #dee2e6",
              borderRadius: "8px",
              padding: "1.5rem",
            }}
          >
            {/* Question Header */}
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: "1rem",
                paddingBottom: "1rem",
                borderBottom: "1px solid #dee2e6",
              }}
            >
              <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
                题目 {row.question_id}
              </div>
              <div style={{ display: "flex", gap: "1rem", alignItems: "center" }}>
                {row.skills && row.skills.length > 0 && (
                  <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                    {row.skills.map((skill, i) => (
                      <span
                        key={i}
                        style={{
                          padding: "0.25rem 0.75rem",
                          background: "#e7f3ff",
                          color: "#0066cc",
                          borderRadius: "999px",
                          fontSize: "0.875rem",
                        }}
                      >
                        {skill}
                      </span>
                    ))}
                  </div>
                )}
                <div
                  style={{
                    padding: "0.5rem 1rem",
                    background:
                      (row.student_score / row.max_score) >= 0.8
                        ? "#d4edda"
                        : (row.student_score / row.max_score) >= 0.6
                        ? "#fff3cd"
                        : "#f8d7da",
                    color:
                      (row.student_score / row.max_score) >= 0.8
                        ? "#155724"
                        : (row.student_score / row.max_score) >= 0.6
                        ? "#856404"
                        : "#721c24",
                    borderRadius: "4px",
                    fontWeight: "600",
                  }}
                >
                  {row.student_score.toFixed(1)} / {row.max_score.toFixed(1)}
                </div>
              </div>
            </div>

            {/* Student Answer */}
            {row.student_answer && (
              <div style={{ marginBottom: "1rem" }}>
                <div
                  style={{
                    fontSize: "0.875rem",
                    color: "#6c757d",
                    fontWeight: "600",
                    marginBottom: "0.5rem",
                  }}
                >
                  学生答案:
                </div>
                <div
                  style={{
                    padding: "1rem",
                    background: "#f8f9fa",
                    borderRadius: "4px",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  <MathText text={row.student_answer} />
                </div>
              </div>
            )}

            {/* Correct Answer */}
            {row.correct_answer && (
              <div style={{ marginBottom: "1rem" }}>
                <div
                  style={{
                    fontSize: "0.875rem",
                    color: "#6c757d",
                    fontWeight: "600",
                    marginBottom: "0.5rem",
                  }}
                >
                  标准答案:
                </div>
                <div
                  style={{
                    padding: "1rem",
                    background: "#e7f3ff",
                    borderRadius: "4px",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  <MathText text={row.correct_answer} />
                </div>
              </div>
            )}

            {/* Judgement */}
            {row.judgement && (
              <div>
                <div
                  style={{
                    fontSize: "0.875rem",
                    color: "#6c757d",
                    fontWeight: "600",
                    marginBottom: "0.5rem",
                  }}
                >
                  评分说明:
                </div>
                <div
                  style={{
                    padding: "1rem",
                    background: "#fff3cd",
                    borderRadius: "4px",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  <MathText text={row.judgement} />
                </div>
              </div>
            )}
          </div>
        ))}
      </div>

      {evidence.evidence_rows.length === 0 && (
        <div
          style={{
            padding: "3rem",
            textAlign: "center",
            background: "#f8f9fa",
            borderRadius: "8px",
            color: "#6c757d",
          }}
        >
          暂无答题数据
        </div>
      )}
    </div>
  );
}
