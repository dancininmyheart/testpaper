import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { getProjectStudents, type ProjectStudent } from "../api/projects";

export default function ProjectStudentsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const [students, setStudents] = useState<ProjectStudent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!projectId) return;

    setLoading(true);
    setError(null);

    getProjectStudents(projectId)
      .then((data) => {
        setStudents(data.students);
        setLoading(false);
      })
      .catch((err) => {
        setError(err.message || "加载学生列表失败");
        setLoading(false);
      });
  }, [projectId]);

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

  return (
    <div style={{ padding: "2rem", maxWidth: "1200px", margin: "0 auto" }}>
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
        <h1 style={{ margin: 0 }}>学生审核证据列表</h1>
      </div>

      <div style={{ marginBottom: "1rem", color: "#6c757d" }}>
        共 {students.length} 个学生
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))",
          gap: "1rem",
        }}
      >
        {students.map((student) => (
          <div
            key={student.revision_id}
            style={{
              background: "#f8f9fa",
              border: "1px solid #dee2e6",
              borderRadius: "8px",
              padding: "1.5rem",
              cursor: "pointer",
              transition: "all 0.2s",
            }}
            onClick={() => navigate(`/evidence/${student.revision_id}`)}
            onMouseEnter={(e) => {
              e.currentTarget.style.background = "#e9ecef";
              e.currentTarget.style.borderColor = "#adb5bd";
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.background = "#f8f9fa";
              e.currentTarget.style.borderColor = "#dee2e6";
            }}
          >
            <div style={{ marginBottom: "1rem" }}>
              <div style={{ fontSize: "1.25rem", fontWeight: "600", marginBottom: "0.5rem" }}>
                {student.student_id}
              </div>
              <div style={{ fontSize: "0.875rem", color: "#6c757d" }}>
                Revision #{student.revision_id}
              </div>
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "1fr 1fr",
                gap: "0.5rem",
                marginBottom: "1rem",
              }}
            >
              <div>
                <div style={{ fontSize: "0.875rem", color: "#6c757d" }}>得分</div>
                <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
                  {student.total_score.toFixed(1)}
                </div>
              </div>
              <div>
                <div style={{ fontSize: "0.875rem", color: "#6c757d" }}>满分</div>
                <div style={{ fontSize: "1.125rem", fontWeight: "600" }}>
                  {student.max_score.toFixed(1)}
                </div>
              </div>
            </div>

            <div style={{ marginBottom: "1rem" }}>
              <div style={{ fontSize: "0.875rem", color: "#6c757d", marginBottom: "0.25rem" }}>
                得分率
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                <div
                  style={{
                    flex: 1,
                    height: "8px",
                    background: "#e9ecef",
                    borderRadius: "4px",
                    overflow: "hidden",
                  }}
                >
                  <div
                    style={{
                      width: `${student.score_rate}%`,
                      height: "100%",
                      background:
                        student.score_rate >= 80
                          ? "#28a745"
                          : student.score_rate >= 60
                          ? "#ffc107"
                          : "#dc3545",
                      transition: "width 0.3s",
                    }}
                  />
                </div>
                <div style={{ fontSize: "1rem", fontWeight: "600", minWidth: "50px" }}>
                  {student.score_rate.toFixed(1)}%
                </div>
              </div>
            </div>

            {student.reviewed_at && (
              <div style={{ fontSize: "0.75rem", color: "#6c757d" }}>
                审核时间: {new Date(student.reviewed_at).toLocaleString("zh-CN")}
              </div>
            )}
          </div>
        ))}
      </div>

      {students.length === 0 && (
        <div
          style={{
            padding: "3rem",
            textAlign: "center",
            background: "#f8f9fa",
            borderRadius: "8px",
            color: "#6c757d",
          }}
        >
          暂无学生数据
        </div>
      )}
    </div>
  );
}
