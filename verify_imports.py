"""Quick verification script - Test core module imports"""
import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

print("=" * 60)
print("Group Portrait & Temporal Modeling - Import Verification")
print("=" * 60)

try:
    from backend.domain.portraits import (
        LearningScope,
        ScoringManifest,
        LearningContext,
        SkillObservation,
        ComparisonQualification,
        PortraitVersionToken,
        validate_skill_weights,
    )
    print("[OK] backend.domain.portraits")
except Exception as e:
    print(f"[FAIL] backend.domain.portraits: {e}")
    sys.exit(1)

try:
    from backend.application.exam_observations import (
        extract_evidence_rows,
        extract_row_skills,
        compute_skill_weights,
        build_exam_skill_observations,
        aggregate_group_skill_metrics,
    )
    print("[OK] backend.application.exam_observations")
except Exception as e:
    print(f"[FAIL] backend.application.exam_observations: {e}")
    sys.exit(1)

try:
    from backend.application.ports.learning_evidence import ApprovedEvidencePort
    print("[OK] backend.application.ports.learning_evidence")
except Exception as e:
    print(f"[FAIL] backend.application.ports.learning_evidence: {e}")
    sys.exit(1)

try:
    from backend.application.group_portrait_service import GroupPortraitService
    print("[OK] backend.application.group_portrait_service")
except Exception as e:
    print(f"[FAIL] backend.application.group_portrait_service: {e}")
    sys.exit(1)

try:
    from backend.infrastructure.repositories.learning_portraits import (
        LearningPortraitRepository,
    )
    print("[OK] backend.infrastructure.repositories.learning_portraits")
except Exception as e:
    print(f"[FAIL] backend.infrastructure.repositories.learning_portraits: {e}")
    sys.exit(1)

print()
print("=" * 60)
print("SUCCESS: All core modules imported successfully!")
print("=" * 60)
print()
print("Next step: Run test suites")
print("  python -m pytest tests/modeling/test_portrait_metrics.py -v")
print("  python -m pytest tests/platform/test_portrait_evidence_queries.py -v")
