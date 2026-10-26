/**
 * Group Portrait Page
 *
 * Displays aggregated learning metrics for all students in a project.
 * Shows skill mastery levels, risk indicators, and coverage statistics.
 */

import React, { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { getProjectPortrait, GroupPortraitResponse, SkillMetric } from '../api/portraits';

export const GroupPortraitPage: React.FC = () => {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();

  const [portrait, setPortrait] = useState<GroupPortraitResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [subjectFilter, setSubjectFilter] = useState<string>('');

  const loadPortrait = async () => {
    if (!projectId) return;

    setLoading(true);
    setError(null);

    try {
      const data = await getProjectPortrait(
        parseInt(projectId, 10),
        subjectFilter || undefined
      );
      setPortrait(data);
    } catch (err: any) {
      const message = err.response?.data?.error || err.message || '加载群体画像失败';
      setError(message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPortrait();
  }, [projectId, subjectFilter]);

  const getRiskLevel = (meanValue: number): { label: string; color: string } => {
    if (meanValue >= 0.7) return { label: '低', color: '#10b981' };
    if (meanValue >= 0.4) return { label: '中', color: '#f59e0b' };
    return { label: '高', color: '#ef4444' };
  };

  const getEvidenceStrengthLabel = (strength: string): string => {
    const labels: Record<string, string> = {
      weak: '弱',
      moderate: '中',
      strong: '强',
    };
    return labels[strength] || strength;
  };

  if (loading) {
    return (
      <div style={styles.container}>
        <div style={styles.loading}>加载中...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div style={styles.container}>
        <div style={styles.error}>
          <h3>加载失败</h3>
          <p>{error}</p>
          <button onClick={() => navigate(-1)} style={styles.button}>
            返回
          </button>
        </div>
      </div>
    );
  }

  if (!portrait || portrait.skill_metrics.length === 0) {
    return (
      <div style={styles.container}>
        <div style={styles.empty}>
          <h3>暂无数据</h3>
          <p>该项目尚无审核通过的试卷数据</p>
          <button onClick={() => navigate(-1)} style={styles.button}>
            返回
          </button>
        </div>
      </div>
    );
  }

  const sortedSkills = [...portrait.skill_metrics].sort(
    (a, b) => a.mean_value - b.mean_value
  );

  return (
    <div style={styles.container}>
      <header style={styles.header}>
        <h1 style={styles.title}>群体学习画像</h1>
        <div style={styles.actions}>
          <button
            onClick={() => navigate(`/projects/${projectId}/students`)}
            style={{ ...styles.button, backgroundColor: '#10b981' }}
          >
            查看学生列表
          </button>
          <button onClick={() => navigate(-1)} style={styles.button}>
            返回
          </button>
          <button onClick={loadPortrait} style={styles.button}>
            刷新
          </button>
        </div>
      </header>

      <div style={styles.coverageCard}>
        <h3 style={styles.cardTitle}>审核覆盖率</h3>
        <div style={styles.coverageStats}>
          <div style={styles.stat}>
            <span style={styles.statLabel}>总学生数</span>
            <span style={styles.statValue}>{portrait.coverage.total_students}</span>
          </div>
          <div style={styles.stat}>
            <span style={styles.statLabel}>已审核</span>
            <span style={styles.statValue}>{portrait.coverage.reviewed_students}</span>
          </div>
          <div style={styles.stat}>
            <span style={styles.statLabel}>覆盖率</span>
            <span style={styles.statValue}>
              {(portrait.coverage.coverage_rate * 100).toFixed(1)}%
            </span>
          </div>
        </div>
      </div>

      <div style={styles.skillsSection}>
        <h3 style={styles.sectionTitle}>知识点掌握情况</h3>
        <div style={styles.skillsList}>
          {sortedSkills.map((skill) => {
            const risk = getRiskLevel(skill.mean_value);
            return (
              <div key={skill.skill_id} style={styles.skillCard}>
                <div style={styles.skillHeader}>
                  <h4 style={styles.skillName}>{skill.skill_name}</h4>
                  <span
                    style={{
                      ...styles.riskBadge,
                      backgroundColor: risk.color,
                    }}
                  >
                    风险: {risk.label}
                  </span>
                </div>
                <div style={styles.skillStats}>
                  <div style={styles.skillStat}>
                    <span style={styles.skillStatLabel}>平均掌握度</span>
                    <span style={styles.skillStatValue}>
                      {(skill.mean_value * 100).toFixed(1)}%
                    </span>
                  </div>
                  <div style={styles.skillStat}>
                    <span style={styles.skillStatLabel}>学生数</span>
                    <span style={styles.skillStatValue}>{skill.student_count}</span>
                  </div>
                  <div style={styles.skillStat}>
                    <span style={styles.skillStatLabel}>题目数</span>
                    <span style={styles.skillStatValue}>{skill.question_count}</span>
                  </div>
                  <div style={styles.skillStat}>
                    <span style={styles.skillStatLabel}>证据强度</span>
                    <span style={styles.skillStatValue}>
                      {getEvidenceStrengthLabel(skill.evidence_strength)}
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  container: {
    padding: '24px',
    maxWidth: '1200px',
    margin: '0 auto',
  },
  header: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '24px',
  },
  title: {
    fontSize: '28px',
    fontWeight: 600,
    margin: 0,
  },
  actions: {
    display: 'flex',
    gap: '12px',
  },
  button: {
    padding: '8px 16px',
    backgroundColor: '#3b82f6',
    color: 'white',
    border: 'none',
    borderRadius: '6px',
    cursor: 'pointer',
    fontSize: '14px',
  },
  loading: {
    textAlign: 'center',
    padding: '48px',
    fontSize: '18px',
    color: '#6b7280',
  },
  error: {
    textAlign: 'center',
    padding: '48px',
    color: '#ef4444',
  },
  empty: {
    textAlign: 'center',
    padding: '48px',
    color: '#6b7280',
  },
  coverageCard: {
    backgroundColor: '#f9fafb',
    padding: '20px',
    borderRadius: '8px',
    marginBottom: '24px',
  },
  cardTitle: {
    fontSize: '18px',
    fontWeight: 600,
    marginBottom: '16px',
  },
  coverageStats: {
    display: 'grid',
    gridTemplateColumns: 'repeat(3, 1fr)',
    gap: '16px',
  },
  stat: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  statLabel: {
    fontSize: '14px',
    color: '#6b7280',
  },
  statValue: {
    fontSize: '24px',
    fontWeight: 600,
    color: '#111827',
  },
  skillsSection: {
    marginTop: '32px',
  },
  sectionTitle: {
    fontSize: '20px',
    fontWeight: 600,
    marginBottom: '16px',
  },
  skillsList: {
    display: 'grid',
    gap: '16px',
  },
  skillCard: {
    backgroundColor: 'white',
    border: '1px solid #e5e7eb',
    borderRadius: '8px',
    padding: '20px',
  },
  skillHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: '16px',
  },
  skillName: {
    fontSize: '16px',
    fontWeight: 600,
    margin: 0,
  },
  riskBadge: {
    padding: '4px 12px',
    borderRadius: '999px',
    color: 'white',
    fontSize: '12px',
    fontWeight: 600,
  },
  skillStats: {
    display: 'grid',
    gridTemplateColumns: 'repeat(4, 1fr)',
    gap: '16px',
  },
  skillStat: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  skillStatLabel: {
    fontSize: '12px',
    color: '#6b7280',
  },
  skillStatValue: {
    fontSize: '16px',
    fontWeight: 600,
    color: '#111827',
  },
};
