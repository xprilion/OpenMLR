"""The paper UI and agent use the same persisted manuscript, with owner checks."""

import json
from unittest.mock import AsyncMock, patch

from openmlr.db import operations as ops
from openmlr.tools.writing import _save_project


async def _make_paper(db, user):
    conv = await ops.create_conversation(db, user.id, title="Research")
    paper = {
        "title": "Measured findings",
        "outline": [{"id": "intro", "title": "Introduction"}],
        "sections": {"intro": "Supported claim [@source]."},
        "bibliography": [
            {
                "key": "source",
                "title": "A source",
                "author": "Author",
                "year": "2025",
                "url": "https://example.org/source",
            }
        ],
    }
    await _save_project(conv.id, paper, db=db)
    return conv, paper


async def test_persisted_view_revision_and_export(auth_client, db_session, test_user):
    conv, paper = await _make_paper(db_session, test_user)
    url = f"/api/conversations/{conv.uuid}/paper"
    response = await auth_client.get(url)
    assert response.status_code == 200
    assert response.json()["paper"] == paper
    assert response.json()["checks"]["ready"]
    response = await auth_client.put(
        url + "/section",
        json={
            "section_id": "intro",
            "content": "Revised claim [@source].",
            "previous_content": paper["sections"]["intro"],
        },
    )
    assert response.status_code == 200
    resource = await ops.get_resource_by_id(db_session, f"paper-meta-{conv.id}")
    await db_session.refresh(resource)
    assert json.loads(resource.content)["sections"]["intro"] == "Revised claim [@source]."
    exported = (await auth_client.get(url + "/export")).json()
    assert r"\cite{source}" in exported["latex"]
    assert r"\bibliography{references}" in exported["latex"]
    assert "@misc{source" in exported["bibtex"]


async def test_stale_revision_cannot_overwrite_paper(auth_client, db_session, test_user):
    conv, paper = await _make_paper(db_session, test_user)
    url = f"/api/conversations/{conv.uuid}/paper/section"
    with patch("openmlr.routes.writing._save_project", new=AsyncMock()) as save:
        response = await auth_client.put(
            url,
            json={"section_id": "intro", "content": "Overwrite", "previous_content": "Old version"},
        )
    assert response.status_code == 409
    save.assert_not_called()


async def test_other_users_cannot_read_or_export_paper(auth_client, db_session):
    from openmlr.db.models import User

    other = User(username="other", password_hash="unused")
    db_session.add(other)
    await db_session.commit()
    conv, _ = await _make_paper(db_session, other)
    assert (await auth_client.get(f"/api/conversations/{conv.uuid}/paper")).status_code == 404
    assert (
        await auth_client.get(f"/api/conversations/{conv.uuid}/paper/export")
    ).status_code == 404


async def test_empty_paper_state_is_honest(auth_client, db_session, test_user):
    conv = await ops.create_conversation(db_session, test_user.id)
    response = await auth_client.get(f"/api/conversations/{conv.uuid}/paper")
    assert response.status_code == 200
    assert response.json()["paper"] is None
    assert not response.json()["checks"]["ready"]


async def test_review_api_inherits_user_local_provider(auth_client, db_session, test_user):
    from unittest.mock import MagicMock

    await ops.set_user_setting(db_session, test_user.id, "agent", "default_model", "ollama/small")
    await ops.set_user_setting(
        db_session, test_user.id, "providers", "ollama_api_base", "http://localhost:11434/v1"
    )
    result = MagicMock()
    result.to_dict.return_value = {}
    with patch("openmlr.routes.review.PeerReviewSimulator") as simulator:
        simulator.return_value.evaluate_submission = AsyncMock(return_value=result)
        simulator.return_value.format_markdown_report.return_value = "Fixture review"
        response = await auth_client.post(
            "/api/review/evaluate", json={"submission_text": "A synthetic review fixture."}
        )
        assert response.status_code == 200
        config = simulator.return_value.evaluate_submission.call_args.kwargs["config"]
        assert config.model_name == "ollama/small"
        assert config.custom_providers[0]["api_base"] == "http://localhost:11434/v1"


async def test_compiled_pdf_is_served_for_inline_preview(
    auth_client, db_session, test_user, tmp_path
):
    from openmlr.db.models import Project

    project = Project(
        user_id=test_user.id, name="PDF workspace", slug="pdf-preview", workspace_path=str(tmp_path)
    )
    db_session.add(project)
    await db_session.commit()
    (tmp_path / "paper.pdf").write_bytes(b"%PDF-1.5 fixture")
    response = await auth_client.get(f"/api/projects/{project.uuid}/files/paper.pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
