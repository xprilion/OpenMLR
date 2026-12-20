"""Manuscript view and editing share the agent's persisted paper state."""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import operations as ops
from ..db.engine import get_db
from ..db.models import User
from ..dependencies import get_current_user
from ..tools.latex_compiler import markdown_to_latex
from ..tools.writing import (
    _get_author_info,
    _get_draft_from_proj,
    _save_project,
    check_manuscript,
    outline_sections,
    project_bibtex,
)

router = APIRouter(prefix="/api/conversations", tags=["writing"])


async def _paper(uuid, user, db):
    conv = await ops.get_conversation_by_uuid(db, uuid)
    if not conv or conv.user_id != user.id:
        raise HTTPException(404, "Conversation not found")
    resource = await ops.get_resource_by_id(db, f"paper-meta-{conv.id}")
    proj = json.loads(resource.content) if resource and resource.content else None
    return conv, proj


@router.get("/{uuid}/paper")
async def get_paper(
    uuid: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    conv, proj = await _paper(uuid, user, db)
    author = await _get_author_info(db, conv.id)
    draft = _get_draft_from_proj(proj, author)[0] if proj else ""
    return {"paper": proj, "draft": draft, "checks": check_manuscript(proj)}


class SectionEdit(BaseModel):
    section_id: str
    content: str
    previous_content: str


@router.put("/{uuid}/paper/section")
async def save_section(
    uuid: str,
    body: SectionEdit,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    conv, proj = await _paper(uuid, user, db)
    if not proj:
        raise HTTPException(404, "No paper exists")
    if body.section_id not in {s["id"] for s in outline_sections(proj.get("outline", []))}:
        raise HTTPException(400, "Unknown section")
    if proj["sections"].get(body.section_id, "") != body.previous_content:
        raise HTTPException(409, "This section changed. Reload it before saving your revision.")
    proj["sections"][body.section_id] = body.content
    await _save_project(conv.id, proj, db=db)
    return {"ok": True, "checks": check_manuscript(proj)}


@router.get("/{uuid}/paper/export")
async def export_paper(
    uuid: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    conv, proj = await _paper(uuid, user, db)
    if not proj:
        raise HTTPException(404, "No paper exists")
    author = await _get_author_info(db, conv.id)
    draft, _ = _get_draft_from_proj(proj, author)
    body, _ = _get_draft_from_proj(proj, include_references=False)
    bib = project_bibtex(proj)
    return {
        "markdown": draft,
        "bibtex": bib,
        "latex": markdown_to_latex(body, title=proj["title"], author_info=author, bib_content=bib),
        "checks": check_manuscript(proj),
    }
