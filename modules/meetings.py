import json
from datetime import datetime, timedelta, date, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from sqlalchemy import or_

from database import get_db
from modules.auth import get_current_user
from models import User, Organization, Assessment, OrganizationUserAssignment, Subsidiary
from models.organization_region import OrganizationRegion
from models.meeting import Meeting, MeetingActionItem
from schemas.meeting import MeetingCreate, MeetingUpdate, MeetingActionItemInput, MeetingActionItemUpdate
from services.organization_access_service import is_platform_admin

router = APIRouter(prefix="/api/v1/meetings", tags=["Meetings"])


def _roles(user):
    return {role.name for role in user.roles}


def _can_manage(user):
    return is_platform_admin(user) or bool(_roles(user).intersection({"grc_manager", "grc_analyst"}))


def _accessible_meetings(db, user):
    query = db.query(Meeting)
    if is_platform_admin(user):
        return query

    role_names = _roles(user)
    org_ids = [
        row[0] for row in db.query(OrganizationUserAssignment.organization_id)
        .filter(
            OrganizationUserAssignment.user_id == user.id,
            OrganizationUserAssignment.is_active.is_(True),
        ).all()
    ]
    if org_ids and role_names.intersection({"grc_manager", "grc_analyst", "viewer"}):
        return query.filter(Meeting.organization_id.in_(org_ids))

    if "reviewer" in role_names:
        assigned_assessment_ids = db.query(Assessment.id).filter(
            Assessment.assigned_reviewer_id == user.id
        )
        return query.filter(Meeting.assessment_id.in_(assigned_assessment_ids))

    return query.filter(Meeting.id == -1)


def _serialize_action(item):
    return {
        "id": item.id,
        "title": item.title,
        "description": item.description,
        "assigned_to": item.assigned_to,
        "due_date": item.due_date.isoformat() if item.due_date else None,
        "status": item.status,
    }


def _serialize_meeting(db, meeting):
    organization = db.query(Organization).filter(Organization.id == meeting.organization_id).first()
    assessment = db.query(Assessment).filter(Assessment.id == meeting.assessment_id).first() if meeting.assessment_id else None
    actions = db.query(MeetingActionItem).filter(
        MeetingActionItem.meeting_id == meeting.id
    ).order_by(MeetingActionItem.due_date.asc().nullslast(), MeetingActionItem.id.asc()).all()
    try:
        participants = json.loads(meeting.participants_json or "[]")
        if not isinstance(participants, list):
            participants = []
    except (TypeError, ValueError):
        participants = []
    subsidiary = db.query(Subsidiary).filter(Subsidiary.id == meeting.subsidiary_id).first() if meeting.subsidiary_id else None
    region = db.query(OrganizationRegion).filter(OrganizationRegion.id == subsidiary.region_id).first() if subsidiary else None
    return {
        "id": meeting.id,
        "organization_id": meeting.organization_id,
        "organization_name": organization.name if organization else None,
        "assessment_id": meeting.assessment_id,
        "subsidiary_id": meeting.subsidiary_id,
        "subsidiary_name": subsidiary.name if subsidiary else None,
        "region_id": subsidiary.region_id if subsidiary else None,
        "region_name": region.region_name if region else None,
        "assessment_name": assessment.assessment_name if assessment else None,
        "title": meeting.title,
        "meeting_type": meeting.meeting_type,
        "purpose": meeting.purpose,
        "agenda": meeting.agenda,
        "meeting_datetime": meeting.meeting_datetime.isoformat() if meeting.meeting_datetime else None,
        "duration_minutes": meeting.duration_minutes,
        "timezone_name": meeting.timezone_name,
        "meeting_link": meeting.meeting_link,
        "location": meeting.location,
        "participants": participants,
        "status": meeting.status,
        "minutes": meeting.minutes,
        "feedback": meeting.feedback,
        "decisions": meeting.decisions,
        "action_items": [_serialize_action(item) for item in actions],
        "created_at": meeting.created_at.isoformat() if meeting.created_at else None,
        "updated_at": meeting.updated_at.isoformat() if meeting.updated_at else None,
    }


def _get_accessible_meeting(db, user, meeting_id):
    meeting = _accessible_meetings(db, user).filter(Meeting.id == meeting_id).first()
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found.")
    return meeting


def _validate_assessment(db, organization_id, assessment_id):
    if assessment_id is None:
        return
    assessment = db.query(Assessment).filter(
        Assessment.id == assessment_id,
        Assessment.organization_id == organization_id,
    ).first()
    if not assessment:
        raise HTTPException(status_code=400, detail="The selected assessment does not belong to this organization.")


@router.get("")
def list_meetings(
    organization_id: int | None = Query(default=None),
    subsidiary_id: int | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    period: str = Query(default="all", pattern="^(all|upcoming|past)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = _accessible_meetings(db, current_user)
    if organization_id is not None:
        query = query.filter(Meeting.organization_id == organization_id)
    if subsidiary_id is not None:
        query = query.filter(Meeting.subsidiary_id == subsidiary_id)
    if status_filter:
        query = query.filter(Meeting.status == status_filter)
    now = datetime.now(timezone.utc)
    if period == "upcoming":
        query = query.filter(Meeting.meeting_datetime >= now, Meeting.status == "scheduled")
    elif period == "past":
        query = query.filter(or_(Meeting.meeting_datetime < now, Meeting.status.in_(["completed", "cancelled"])))
    rows = query.order_by(Meeting.meeting_datetime.desc()).limit(500).all()
    return {"items": [_serialize_meeting(db, row) for row in rows], "total": len(rows)}


@router.get("/reminders")
def meeting_reminders(
    organization_id: int | None = Query(default=None),
    subsidiary_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    upcoming_query = _accessible_meetings(db, current_user).filter(
        Meeting.status == "scheduled",
        Meeting.meeting_datetime >= now,
        Meeting.meeting_datetime <= now + timedelta(days=7),
    )
    if organization_id is not None:
        upcoming_query = upcoming_query.filter(Meeting.organization_id == organization_id)
    if subsidiary_id is not None:
        upcoming_query = upcoming_query.filter(Meeting.subsidiary_id == subsidiary_id)
    upcoming = upcoming_query.order_by(Meeting.meeting_datetime.asc()).limit(20).all()

    accessible_ids = _accessible_meetings(db, current_user).with_entities(Meeting.id).subquery()
    overdue = db.query(MeetingActionItem).join(
        Meeting, Meeting.id == MeetingActionItem.meeting_id
    ).filter(
        Meeting.id.in_(accessible_ids),
        MeetingActionItem.status != "completed",
        MeetingActionItem.due_date < date.today(),
    )
    if organization_id is not None:
        overdue = overdue.filter(Meeting.organization_id == organization_id)
    if subsidiary_id is not None:
        overdue = overdue.filter(Meeting.subsidiary_id == subsidiary_id)
    overdue_items = overdue.order_by(MeetingActionItem.due_date.asc()).limit(30).all()

    return {
        "upcoming_meetings": [_serialize_meeting(db, row) for row in upcoming],
        "overdue_action_items": [
            {
                **_serialize_action(item),
                "meeting_id": item.meeting_id,
                "meeting_title": db.query(Meeting.title).filter(Meeting.id == item.meeting_id).scalar(),
                "subsidiary_name": db.query(Subsidiary.name).join(Meeting, Meeting.subsidiary_id == Subsidiary.id).filter(Meeting.id == item.meeting_id).scalar(),
                "region_name": db.query(OrganizationRegion.region_name).join(Subsidiary, Subsidiary.region_id == OrganizationRegion.id).join(Meeting, Meeting.subsidiary_id == Subsidiary.id).filter(Meeting.id == item.meeting_id).scalar(),
            }
            for item in overdue_items
        ],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_meeting(
    payload: MeetingCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="Only platform administrators, GRC managers or GRC analysts can schedule meetings.")
    if not is_platform_admin(current_user):
        assigned = db.query(OrganizationUserAssignment.id).filter(
            OrganizationUserAssignment.user_id == current_user.id,
            OrganizationUserAssignment.organization_id == payload.organization_id,
            OrganizationUserAssignment.is_active.is_(True),
        ).first()
        if not assigned:
            raise HTTPException(status_code=403, detail="You are not assigned to this organization.")
    organization = db.query(Organization).filter(
        Organization.id == payload.organization_id,
        Organization.is_active.is_(True),
    ).first()
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found.")
    _validate_assessment(db, payload.organization_id, payload.assessment_id)
    if payload.subsidiary_id is not None:
        subsidiary = db.query(Subsidiary).filter(Subsidiary.id == payload.subsidiary_id, Subsidiary.organization_id == payload.organization_id, Subsidiary.is_active.is_(True)).first()
        if not subsidiary:
            raise HTTPException(status_code=400, detail="The selected subsidiary does not belong to this organization or is inactive.")

    meeting = Meeting(
        organization_id=payload.organization_id,
        subsidiary_id=payload.subsidiary_id,
        assessment_id=payload.assessment_id,
        title=payload.title.strip(),
        meeting_type=payload.meeting_type,
        purpose=payload.purpose,
        agenda=payload.agenda,
        meeting_datetime=payload.meeting_datetime,
        duration_minutes=payload.duration_minutes,
        timezone_name=payload.timezone_name,
        meeting_link=payload.meeting_link,
        location=payload.location,
        participants_json=json.dumps([p.strip() for p in payload.participants if p.strip()]),
        status=payload.status,
        minutes=payload.minutes,
        feedback=payload.feedback,
        decisions=payload.decisions,
        created_by=current_user.id,
    )
    db.add(meeting)
    db.flush()
    for action in payload.action_items:
        db.add(MeetingActionItem(
            meeting_id=meeting.id,
            title=action.title.strip(),
            description=action.description,
            assigned_to=action.assigned_to,
            due_date=action.due_date,
            status=action.status,
        ))
    db.commit()
    db.refresh(meeting)
    return _serialize_meeting(db, meeting)


@router.patch("/{meeting_id}")
def update_meeting(
    meeting_id: int,
    payload: MeetingUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="You do not have permission to update meetings.")
    meeting = _get_accessible_meeting(db, current_user, meeting_id)
    changes = payload.model_dump(exclude_unset=True)
    if "assessment_id" in changes:
        _validate_assessment(db, meeting.organization_id, changes["assessment_id"])
    if "participants" in changes:
        changes["participants_json"] = json.dumps([p.strip() for p in (changes.pop("participants") or []) if p.strip()])
    for key, value in changes.items():
        setattr(meeting, key, value)
    db.commit()
    db.refresh(meeting)
    return _serialize_meeting(db, meeting)


@router.patch("/{meeting_id}/action-items/{action_id}")
def update_meeting_action_item(
    meeting_id: int,
    action_id: int,
    payload: MeetingActionItemUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="You do not have permission to update meeting action items.")
    meeting = _get_accessible_meeting(db, current_user, meeting_id)
    item = db.query(MeetingActionItem).filter(
        MeetingActionItem.id == action_id,
        MeetingActionItem.meeting_id == meeting.id,
    ).first()
    if not item:
        raise HTTPException(status_code=404, detail="Action item not found.")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(item, key, value)
    db.commit()
    db.refresh(item)
    return _serialize_action(item)


@router.post("/{meeting_id}/action-items", status_code=status.HTTP_201_CREATED)
def create_meeting_action_item(
    meeting_id: int,
    payload: MeetingActionItemInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not _can_manage(current_user):
        raise HTTPException(status_code=403, detail="You do not have permission to add meeting action items.")
    meeting = _get_accessible_meeting(db, current_user, meeting_id)
    item = MeetingActionItem(
        meeting_id=meeting.id,
        title=payload.title.strip(),
        description=payload.description,
        assigned_to=payload.assigned_to,
        due_date=payload.due_date,
        status=payload.status,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _serialize_action(item)
