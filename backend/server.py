from dotenv import load_dotenv
import os
from pathlib import Path

# Load environment variables FIRST before any other imports that might need them
ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from fastapi import FastAPI, APIRouter, HTTPException, Depends, status, BackgroundTasks, UploadFile, File, Form, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import logging
import socketio
import shutil
from pydantic import BaseModel, Field, EmailStr, ConfigDict, field_validator
from typing import List, Optional, Literal, Dict, Union
import uuid
from datetime import datetime, timezone, timedelta
import bcrypt
import jwt
from player_evaluation import (
    PLAYER_ARCHETYPES, TECHNICAL_METRICS, TACTICAL_METRICS, PHYSICAL_METRICS, MENTAL_METRICS,
    RECOMMENDATION_LEVELS, PlayerEvaluationCreate, PlayerEvaluation, AnalystProfile, AnalystUpdate,
    MetricScore, TechnicalEvaluation, TacticalEvaluation, PhysicalEvaluation, MentalEvaluation,
    VideoReference, process_evaluation_data, get_player_evolution, generate_evaluation_pdf
)
from chat_video_manager import ChatRoomManager, VideoSessionManager, ChatMessage
from chat_requests import ChatRequest, ChatRequestCreate, ChatRequestResponse
from ai_service import get_recruitment_chat_response, parse_player_search_query
from player_matching import (
    generate_benchmark_data, load_benchmark_data, get_player_match_scores,
    build_player_dict_from_transfermarkt_url, calculate_match_score_for_opportunity,
    AVAILABLE_LEAGUES, DEFAULT_LEAGUES
)
from subscription_plans import SUBSCRIPTION_PLANS, get_plan, get_plans_for_role, create_subscription, is_subscription_active, get_default_plan
from email_service import (
    send_player_welcome, send_org_application_received, send_org_approved,
    send_analyst_invitation, send_application_status_update, send_credit_purchase_confirmation,
    send_chat_request_received, send_chat_request_accepted, send_chat_request_declined, send_new_chat_message,
    send_admin_new_chat_request, send_admin_chat_request_accepted,
    send_opportunity_published, send_unread_messages_reminder,
    send_new_application_received, send_admin_new_user_pending, send_unviewed_applications_digest,
    send_password_reset,
    send_new_opportunity_match, send_admin_new_opportunity,
    send_rejection_with_feedback, send_player_registration_rejection
)

from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

limiter = Limiter(key_func=get_remote_address)

import stripe
stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')

def validate_video_url(url: str) -> bool:
    import re
    if not url:
        return True
    youtube = r'(https?://)?(www\.)?(youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)[a-zA-Z0-9_-]+'
    vimeo = r'(https?://)?(www\.)?vimeo\.com/[0-9]+'
    return bool(re.search(youtube, url) or re.search(vimeo, url))

from credits import REWARD_TYPES, MAX_FREE_CREDITS, OPPORTUNITY_TIERS, CREDIT_PACKS, get_tier_cost, get_pack
from permissions import get_user_status, get_permissions, has_permission
from video_analysis import analyze_highlight_video, calculate_overall_score, analyze_video_with_gemini
from chatbot_service import SoccerMatchChatbot, search_players_from_criteria, search_opportunities_from_criteria, format_player_results, format_opportunity_results
import asyncio
from concurrent.futures import ThreadPoolExecutor

# Background task executor for heavy operations
background_executor = ThreadPoolExecutor(max_workers=2)

# Create uploads directory
UPLOADS_DIR = ROOT_DIR / "uploads" / "videos"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

# Socket.IO Setup
sio = socketio.AsyncServer(async_mode='asgi', cors_allowed_origins='*')
fastapi_app = FastAPI()
fastapi_app.state.limiter = limiter
fastapi_app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
api_router = APIRouter(prefix="/api")
security = HTTPBearer()

# Mount static files for uploaded videos
# Mount static files for news images
fastapi_app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR.parent)), name="uploads")

# Initialize managers
chat_room_manager = ChatRoomManager(db)
video_session_manager = VideoSessionManager(db)
_room_active_users: dict = {}   # room_id → set of user_ids currently in that room
_sid_to_room_user: dict = {}    # sid → (room_id, user_id) for cleanup on disconnect

JWT_SECRET = os.environ['JWT_SECRET']
JWT_ALGORITHM = 'HS256'
JWT_EXPIRATION_HOURS = 24 * 7

# ============ AUTH MODELS ============
class UserRegister(BaseModel):
    email: EmailStr
    password: str
    role: Literal['player', 'club', 'federation', 'agent', 'specialist', 'college', 'analyst', 'academy', 'college_agency']
    name: str
    # Player registration fields
    date_of_birth: Optional[str] = None
    residence_country: Optional[str] = None
    gender: Optional[str] = None
    nationality: Optional[str] = None
    nationality_2: Optional[str] = None
    position: Optional[str] = None
    secondary_position: Optional[str] = None
    looking_for: Optional[list] = None
    playing_level: Optional[str] = None
    height: Optional[int] = None
    weight: Optional[int] = None
    preferred_foot: Optional[str] = None
    highlight_video: Optional[str] = None
    full_game_videos: Optional[list] = None
    phone: Optional[str] = None
    # Club registration fields
    club_name: Optional[str] = None
    division: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    country: Optional[str] = None
    league: Optional[str] = None

    # Specialist fields
    specialist_type: Optional[str] = None
    current_organization: Optional[str] = None
    org_type: Optional[str] = None
    certifications: Optional[str] = None

    # Federation fields
    federation_type: Optional[str] = None
    primary_objective: Optional[str] = None
    age_categories: Optional[list] = None
    eligible_nationalities: Optional[list] = None

    # Agent fields
    license_type: Optional[str] = None
    bio: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    licensing_authority: Optional[str] = None
    license_number: Optional[str] = None
    license_document: Optional[str] = None
    agency_name: Optional[str] = None
    agency_logo: Optional[str] = None
    experience: Optional[str] = None
    primary_market: Optional[str] = None
    regions: Optional[list] = None
    twitter: Optional[str] = None
    recruitment_priorities: Optional[list] = None
    institution_type: Optional[str] = None
    competition_level: Optional[str] = None
    athletic_program: Optional[str] = None
    team_gender: Optional[str] = None
    scholarship: Optional[str] = None
    referral_code: Optional[str] = None
    parental_consent: Optional[bool] = False

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class AuthResponse(BaseModel):
    token: str
    role: str
    user_id: str
    email: str
    name: Optional[str] = None

# ============ PLAYER MODELS ============
class PlayerProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None  # Only visible to admin
    phone: Optional[str] = None  # Only visible to admin
    profile_picture: Optional[str] = None
    position: Optional[str] = None
    age: Optional[int] = None
    nationality: Optional[str] = None  # Primary nationality (kept for backwards compatibility)
    nationality_1: Optional[str] = None  # First nationality
    nationality_2: Optional[str] = None  # Second nationality
    nationality_3: Optional[str] = None  # Third nationality
    height: Optional[int] = None
    weight: Optional[int] = None
    preferred_foot: Optional[str] = None
    current_club: Optional[str] = None
    playing_level: Optional[str] = None
    games: Optional[int] = 0
    goals: Optional[int] = 0
    assists: Optional[int] = 0
    # Current season stats
    season_games: Optional[int] = None
    season_goals: Optional[int] = None
    season_assists: Optional[int] = None
    season_clean_sheets: Optional[int] = None
    season_yellow_cards: Optional[int] = None
    season_red_cards: Optional[int] = None
    season_minutes_played: Optional[int] = None
    season_label: Optional[str] = None
    highlight_video: Optional[str] = None
    cv: Optional[str] = None
    transfermarkt_url: Optional[str] = None  # Transfermarkt profile link
    video_analysis_score: Optional[int] = None  # AI video analysis score
    approved: bool = False
    verified: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    # Extended fields
    residence_country: Optional[str] = None
    current_country: Optional[str] = None
    market_value: Optional[str] = None
    bio: Optional[str] = None
    date_of_birth: Optional[str] = None
    contract_status: Optional[str] = None
    looking_for: Optional[list] = None
    open_to: Optional[list] = None
    representation_status: Optional[str] = None
    agent_name: Optional[str] = None
    agency_name: Optional[str] = None
    jersey_number: Optional[str] = None
    secondary_positions: Optional[list] = None
    national_team: Optional[str] = None
    full_game_videos: Optional[list] = None
    contract_end_date: Optional[str] = None
    languages: Optional[list] = None
    profile_status: Optional[str] = None
    completion_score: Optional[int] = None
    is_premium: Optional[bool] = False
    premium_status: Optional[str] = None
    credits: Optional[int] = 0
    free_messages_used: Optional[int] = 0
    is_minor: Optional[bool] = False
    parental_consent: Optional[bool] = None
    parental_consent_form_received: Optional[bool] = False
    # Additional public fields
    gender: Optional[str] = None
    secondary_position: Optional[str] = None
    league: Optional[str] = None
    instagram: Optional[str] = None
    twitter: Optional[str] = None
    linkedin: Optional[str] = None
    has_baccalaureate: Optional[bool] = None
    bac_year: Optional[int] = None
    bac_grade: Optional[str] = None
    english_level: Optional[int] = None
    has_postsecondary: Optional[bool] = None
    postsecondary_start_date: Optional[str] = None
    annual_budget: Optional[str] = None
    rejected: Optional[bool] = False
    rejection_reasons: Optional[list] = None
    rejection_message: Optional[str] = None
    rejected_at: Optional[str] = None


# Helper function to strip private info from player data

async def attach_applicant_counts(opportunities: list) -> list:
    for opp in opportunities:
        opp["applicants_count"] = await db.applications.count_documents({"opportunity_id": opp["id"]})
    return opportunities

def strip_player_private_info(player_dict: dict) -> dict:
    """Remove private information from player data for non-admin users.
    Per child-safety policy: email, phone, full date of birth, minor status,
    parental consent, and internal/admin notes must never be visible to
    other roles (clubs, colleges, federations, agents, specialists, other players)."""
    sanitized = player_dict.copy()
    for field in ['email', 'phone', 'date_of_birth', 'is_minor', 'parental_consent', 'admin_notes', 'internal_notes']:
        sanitized.pop(field, None)
    return sanitized


# Helper to get all nationalities from a player
def get_player_nationalities(player: dict) -> List[str]:
    """Get all nationalities from a player document"""
    nationalities = []
    for key in ['nationality', 'nationality_1', 'nationality_2', 'nationality_3']:
        val = player.get(key)
        if val and val not in nationalities:
            nationalities.append(val)
    return nationalities


class PlayerUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: Optional[str] = None
    profile_picture: Optional[str] = None
    position: Optional[str] = None
    age: Optional[int] = None
    nationality: Optional[str] = None
    nationality_1: Optional[str] = None
    nationality_2: Optional[str] = None
    nationality_3: Optional[str] = None
    height: Optional[int] = None
    weight: Optional[int] = None
    preferred_foot: Optional[str] = None
    current_club: Optional[str] = None
    playing_level: Optional[str] = None
    games: Optional[int] = None
    goals: Optional[int] = None
    assists: Optional[int] = None
    # Current season stats
    season_games: Optional[int] = None
    season_goals: Optional[int] = None
    season_assists: Optional[int] = None
    season_clean_sheets: Optional[int] = None
    season_yellow_cards: Optional[int] = None
    season_red_cards: Optional[int] = None
    season_minutes_played: Optional[int] = None
    season_label: Optional[str] = None
    highlight_video: Optional[str] = None
    cv: Optional[str] = None
    transfermarkt_url: Optional[str] = None
    has_baccalaureate: Optional[bool] = None
    bac_year: Optional[int] = None
    bac_grade: Optional[str] = None
    english_level: Optional[int] = None
    has_postsecondary: Optional[bool] = None
    postsecondary_start_date: Optional[str] = None
    annual_budget: Optional[str] = None
    # Missing fields
    residence_country: Optional[str] = None
    current_country: Optional[str] = None
    market_value: Optional[str] = None
    bio: Optional[str] = None
    date_of_birth: Optional[str] = None
    contract_status: Optional[str] = None
    looking_for: Optional[list] = None
    open_to: Optional[list] = None
    representation_status: Optional[str] = None
    agent_name: Optional[str] = None
    agency_name: Optional[str] = None
    jersey_number: Optional[str] = None
    secondary_positions: Optional[list] = None
    national_team: Optional[str] = None
    date_of_birth: Optional[str] = None
    full_game_videos: Optional[list] = None
    contract_end_date: Optional[str] = None
    languages: Optional[list] = None
    instagram: Optional[str] = None
    twitter: Optional[str] = None
    linkedin: Optional[str] = None


# ============ MATCHING PLAYER NOTIFICATIONS ============
async def notify_orgs_of_new_player(player: dict):
    """Notify organizations when a new player matches their posted opportunities"""
    try:
        position = player.get("position", "")
        playing_level = player.get("playing_level", "")
        nationality = player.get("nationality", "")

        # Find opportunities that match this player
        opportunities = await db.opportunities.find({"status": "published"}, {"_id": 0}).to_list(1000)

        notified_orgs = set()
        for opp in opportunities:
            opp_position = opp.get("position", "")
            opp_level = opp.get("league_level", "")
            club_id = opp.get("club_id", "")

            if club_id in notified_orgs:
                continue

            # Check position match
            position_match = any(
                pos.strip().lower() in opp_position.lower()
                for pos in position.split(",")
            ) if position and opp_position else False

            if position_match:
                await create_notification(
                    club_id,
                    "new_matching_player",
                    f"New player matching your opportunity: {player.get('name', 'A player')} ({position}) just joined!",
                    {
                        "player_id": player.get("user_id"),
                        "player_name": player.get("name"),
                        "position": position,
                        "playing_level": playing_level,
                        "opportunity_id": opp.get("id")
                    }
                )
                notified_orgs.add(club_id)
    except Exception as e:
        print(f"Error notifying orgs: {e}")


async def notify_federations_of_player(player: dict):
    """Notify federations about dual-national or diaspora players"""
    try:
        nationality_1 = player.get("nationality_1") or player.get("nationality", "")
        nationality_2 = player.get("nationality_2", "")
        nationality_3 = player.get("nationality_3", "")
        player_name = player.get("name", "A player")
        player_id = player.get("user_id", "")
        position = player.get("position", "")

        nationalities = [n for n in [nationality_1, nationality_2, nationality_3] if n]
        
        if len(nationalities) < 2:
            return  # Not a dual-national player

        # Find all federations
        federations = await db.federations.find({}, {"_id": 0}).to_list(1000)
        
        for fed in federations:
            fed_country = fed.get("country", "")
            fed_user_id = fed.get("user_id", "")
            if not fed_country or not fed_user_id:
                continue
            
            # Check if any nationality matches federation country
            matching_nats = [n for n in nationalities if fed_country.lower() in n.lower() or n.lower() in fed_country.lower()]
            
            if matching_nats:
                other_nats = [n for n in nationalities if n not in matching_nats]
                other_nats_str = ", ".join(other_nats)
                
                # Is diaspora (primary nationality different from federation country)
                is_diaspora = nationality_1 and fed_country.lower() not in nationality_1.lower()
                
                if is_diaspora:
                    message = f"🌍 Diaspora alert: A {position} player holds {fed_country} nationality and plays at {player.get('playing_level', 'unknown level')}"
                else:
                    message = f"⚡ Dual-national detected: A {position} player holds {', '.join(nationalities)} nationalities"
                
                await create_notification(
                    fed_user_id,
                    "dual_national_detected" if not is_diaspora else "diaspora_detected",
                    message,
                    {
                        "player_id": player_id,
                        "player_name": "Anonymous",  # Anonymized
                        "nationalities": nationalities,
                        "position": position,
                        "is_diaspora": is_diaspora
                    }
                )
    except Exception as e:
        print(f"Error notifying federations: {e}")

# ============ NOTIFICATION HELPER ============
async def create_notification(user_id: str, type: str, message: str, data: dict = {}):
    await db.notifications.insert_one({
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "type": type,
        "message": message,
        "data": data,
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })



# ============ NEWS FEED MODELS ============
class NewsPost(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    content: str
    author: str = "Soccer Match"
    target_roles: List[str] = ["player", "club", "federation", "college", "agent", "specialist", "college_agency"]
    pinned: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class NewsPostCreate(BaseModel):
    title: str
    content: str
    target_roles: List[str] = ["player", "club", "federation", "college", "agent", "specialist", "college_agency"]
    pinned: bool = False
    media_url: Optional[str] = None
    media_type: Optional[str] = None  # "image" or "youtube"

class NewsPostUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    target_roles: Optional[List[str]] = None
    pinned: Optional[bool] = None
    media_url: Optional[str] = None
    media_type: Optional[str] = None

# ============ BADGE & VERIFICATION MODELS ============
AVAILABLE_BADGES = [
    "verified_profile",
    "match_ready",
    "scout_approved",
    "professional_experience",
    "international_player",
    "university_eligible",
    "top_prospect",
    "diaspora_eligible",
    "video_verified",
    "ncaa_ready",
    "njcaa_ready",
    "usports_ready"
]

BADGE_LABELS = {
    "verified_profile": "Verified Profile",
    "match_ready": "Match Ready",
    "scout_approved": "Scout Approved",
    "professional_experience": "Professional Experience",
    "international_player": "International Player",
    "university_eligible": "University Eligible",
    "top_prospect": "Top Prospect",
    "diaspora_eligible": "Diaspora Eligible",
    "video_verified": "Video Verified",
    "ncaa_ready": "NCAA Ready",
    "njcaa_ready": "NJCAA Ready",
    "usports_ready": "U SPORTS Ready"
}

QUALITY_LEVELS = ["Bronze", "Silver", "Gold", "Elite"]

class PlayerVerification(BaseModel):
    user_id: str
    verified: bool = False
    badges: List[str] = []
    quality_level: Optional[str] = None
    quality_score: Optional[int] = None
    admin_notes: List[dict] = []
    activity_log: List[dict] = []
    updated_at: Optional[str] = None

class BadgeUpdate(BaseModel):
    badge: str
    action: Literal["add", "remove"]

class QualityUpdate(BaseModel):
    quality_level: Optional[str] = None
    quality_score: Optional[int] = None

class AdminNote(BaseModel):
    content: str

def calculate_quality_score(player: dict) -> int:
    score = 0
    if player.get("profile_picture"): score += 15
    if player.get("highlight_video"): score += 15
    if player.get("position"): score += 5
    if player.get("nationality"): score += 5
    if player.get("age"): score += 5
    if player.get("current_club"): score += 5
    if player.get("playing_level"): score += 5
    if player.get("bio"): score += 5
    if player.get("transfermarkt_url"): score += 5
    if player.get("goals") is not None: score += 5
    if player.get("assists") is not None: score += 5
    if player.get("verified"): score += 10
    if player.get("nationality_2"): score += 5
    # Full game footage
    score = min(score, 100)
    return score

# ============ RECRUITMENT PIPELINE MODELS ============
class PipelinePlayer(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    org_id: str
    player_id: str
    stage: str = "New Application"
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    scout_assigned: Optional[str] = None
    internal_rating: Optional[int] = None
    notes: List[dict] = []
    tags: List[str] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class PipelinePlayerAdd(BaseModel):
    player_id: str
    stage: str = "New Application"
    priority: Literal["low", "medium", "high", "urgent"] = "medium"
    opportunity_id: Optional[str] = None

class PipelinePlayerUpdate(BaseModel):
    stage: Optional[str] = None
    priority: Optional[Literal["low", "medium", "high", "urgent"]] = None
    scout_assigned: Optional[str] = None
    internal_rating: Optional[int] = None
    tags: Optional[List[str]] = None

class PipelineNote(BaseModel):
    content: str
    type: Literal["note", "scouting", "evaluation"] = "note"

# ============ SCOUTING MODELS ============
class ScoutingNote(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    player_id: str
    author_id: str
    author_name: str
    content: str
    visibility: Literal["private", "group", "org"] = "private"
    shared_with: List[str] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ScoutingNoteCreate(BaseModel):
    player_id: str
    content: str
    visibility: Literal["private", "group", "org"] = "private"
    shared_with: List[str] = []

class ScoutingNoteUpdate(BaseModel):
    content: Optional[str] = None
    visibility: Optional[Literal["private", "group", "org"]] = None
    shared_with: Optional[List[str]] = None

class PostMortem(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    player_id: str
    author_id: str
    author_name: str
    match_date: str
    opponent: str
    position_played: Optional[str] = None
    overall_rating: int
    physical: int
    technical: int
    tactical: int
    mental: int
    strengths: str
    weaknesses: str
    recommendation: Literal["sign", "monitor", "reject"]
    visibility: Literal["private", "group", "org"] = "private"
    shared_with: List[str] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class PostMortemCreate(BaseModel):
    player_id: str
    match_date: str
    opponent: str
    position_played: Optional[str] = None
    overall_rating: int
    physical: int
    technical: int
    tactical: int
    mental: int
    strengths: str
    weaknesses: str
    recommendation: Literal["sign", "monitor", "reject"]
    visibility: Literal["private", "group", "org"] = "private"
    shared_with: List[str] = []

class ScoutingGroup(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    org_id: str
    org_name: str
    admin_id: str
    name: str
    description: Optional[str] = None
    members: List[str] = []
    invite_token: str = Field(default_factory=lambda: str(uuid.uuid4()))
    visibility: Literal["private", "org_wide"] = "private"
    players_tracked: List[str] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ScoutingGroupCreate(BaseModel):
    name: str
    description: Optional[str] = None
    visibility: Literal["private", "org_wide"] = "private"

class GroupMessage(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    group_id: str
    author_id: str
    author_name: str
    content: str
    player_id: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class GroupMessageCreate(BaseModel):
    content: str
    player_id: Optional[str] = None

# ============ MATCH ARCHIVE MODELS ============
class MatchArchiveEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    player_id: str
    video_link: str
    match_date: str
    opponent: str
    competition_level: str
    description: Optional[str] = None
    position_played: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class MatchArchiveCreate(BaseModel):
    video_link: str
    match_date: str
    opponent: str
    competition_level: str
    description: Optional[str] = None
    position_played: Optional[str] = None


# ============ MATCH CALENDAR MODELS ============
class MatchCalendarEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    player_id: str
    match_date: str
    match_time: Optional[str] = None
    location: Optional[str] = None
    stadium: Optional[str] = None
    opponent: str
    competition: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class MatchCalendarCreate(BaseModel):
    match_date: str
    match_time: Optional[str] = None
    location: Optional[str] = None
    stadium: Optional[str] = None
    opponent: str
    competition: Optional[str] = None

# ============ CLUB MODELS ============
class ClubProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    stadium: Optional[str] = None
    founded_year: Optional[int] = None
    league: Optional[str] = None
    league_level: Optional[str] = None
    playing_level: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    description: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    twitter: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    club_sub_status: Optional[str] = None
    approved: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


# Helper function to strip private info from club data
def strip_club_private_info(club_dict: dict) -> dict:
    """Remove private information (email) from club data for non-admin users"""
    sanitized = club_dict.copy()
    sanitized.pop('email', None)
    return sanitized

class ClubUpdate(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    stadium: Optional[str] = None
    founded_year: Optional[int] = None
    league: Optional[str] = None
    league_level: Optional[str] = None
    playing_level: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    description: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    twitter: Optional[str] = None

# ============ COLLEGE AGENCY MODELS ============
class CollegeAgencyProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    approved: bool = False
    status: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class CollegeAgencyUpdate(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None


# ============ COLLEGE MODELS ============
class CollegeProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    conference: Optional[str] = None
    division: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    description: Optional[str] = None
    approved: bool = False
    verified: bool = False
    schema_version: Optional[int] = 1
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: Optional[str] = None

def strip_college_private_info(college_dict: dict) -> dict:
    sanitized = college_dict.copy()
    sanitized.pop("email", None)
    return sanitized

class CollegeUpdate(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    conference: Optional[str] = None
    division: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    description: Optional[str] = None

# ============ FEDERATION MODELS ============
class FederationProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str  # e.g., "Cameroon Football Federation"
    email: Optional[str] = None  # Only visible to admin
    country: str  # The country this federation represents
    logo: Optional[str] = None
    description: Optional[str] = None
    city: Optional[str] = None
    founded_year: Optional[int] = None
    federation_type: Optional[str] = None
    primary_objective: Optional[str] = None
    age_categories: Optional[list] = []
    eligible_nationalities: Optional[list] = []
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    status: Optional[str] = None
    federation_approved_access: Optional[bool] = False
    approved: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def strip_federation_private_info(federation_dict: dict) -> dict:
    """Remove private information from federation data for non-admin users"""
    sanitized = federation_dict.copy()
    sanitized.pop('email', None)
    return sanitized


class FederationUpdate(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    logo: Optional[str] = None
    description: Optional[str] = None
    city: Optional[str] = None
    founded_year: Optional[int] = None
    federation_type: Optional[str] = None
    primary_objective: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None


class AcademyProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    logo: Optional[str] = None
    description: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    status: Optional[str] = None
    approved: bool = False
    verified: Optional[bool] = False
    credits: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AcademyUpdate(BaseModel):
    name: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    logo: Optional[str] = None
    description: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None


class AcademyPlayerCreate(BaseModel):
    name: str
    position: Optional[str] = None
    secondary_position: Optional[str] = None
    nationality: Optional[str] = None
    nationality_2: Optional[str] = None
    date_of_birth: Optional[str] = None
    age: Optional[int] = None
    height: Optional[int] = None
    weight: Optional[int] = None
    preferred_foot: Optional[str] = None
    current_club: Optional[str] = None
    playing_level: Optional[str] = None
    league: Optional[str] = None
    highlight_video: Optional[str] = None
    profile_picture: Optional[str] = None
    gender: Optional[str] = None
    games: Optional[int] = None
    goals: Optional[int] = None
    assists: Optional[int] = None
    season_games: Optional[int] = None
    season_goals: Optional[int] = None
    season_assists: Optional[int] = None
    description: Optional[str] = None
    full_game_videos: Optional[list] = None
    has_agent: Optional[bool] = None


# Federation Team Groups (Senior, U23, U20, U17, U15)
class FederationTeam(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    federation_id: str
    name: str  # e.g., "Senior Team", "U23", "U20", "U17", "U15"
    description: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class FederationTeamCreate(BaseModel):
    name: str
    description: Optional[str] = None


# Player assignment to federation teams
class FederationTeamPlayer(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    team_id: str
    federation_id: str
    player_id: str
    player_name: str
    added_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    notes: Optional[str] = None


class FederationTeamPlayerAdd(BaseModel):
    player_id: str
    notes: Optional[str] = None


# ============ AGENT MODELS ============
AGENT_SPECIALIZATIONS = [
    'Youth Players',
    'Professional Players',
    'International Transfers',
    'Contract Negotiations',
    'Endorsement Deals',
    'Career Management'
]

class AgentProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None  # Only visible to admin
    agency_name: Optional[str] = None
    license_number: Optional[str] = None
    fifa_registered: bool = False
    country: Optional[str] = None
    phone: Optional[str] = None
    # Club registration fields
    club_name: Optional[str] = None
    division: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    profile_picture: Optional[str] = None
    bio: Optional[str] = None
    specializations: List[str] = []  # From AGENT_SPECIALIZATIONS
    years_experience: Optional[int] = None
    players_represented: Optional[int] = 0
    successful_transfers: Optional[int] = 0
    website: Optional[str] = None
    linkedin: Optional[str] = None
    license_type: Optional[str] = None
    licensing_authority: Optional[str] = None
    license_document: Optional[str] = None
    agency_logo: Optional[str] = None
    experience: Optional[str] = None
    primary_market: Optional[str] = None
    secondary_markets: Optional[list] = []
    agent_sub_status: Optional[str] = None
    approved: bool = False
    verified: bool = False
    license_verified: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def strip_agent_private_info(agent_dict: dict) -> dict:
    """Remove private information from agent data for non-admin users"""
    sanitized = agent_dict.copy()
    sanitized.pop('email', None)
    sanitized.pop('phone', None)
    return sanitized


class AgentUpdate(BaseModel):
    name: Optional[str] = None
    agency_name: Optional[str] = None
    license_number: Optional[str] = None
    license_type: Optional[str] = None
    fifa_registered: Optional[bool] = None
    country: Optional[str] = None
    phone: Optional[str] = None
    # Club registration fields
    club_name: Optional[str] = None
    division: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    profile_picture: Optional[str] = None
    bio: Optional[str] = None
    specializations: Optional[List[str]] = None
    years_experience: Optional[int] = None
    players_represented: Optional[int] = None
    successful_transfers: Optional[int] = None
    website: Optional[str] = None
    linkedin: Optional[str] = None


# ============ SPECIALIST MODELS ============
SPECIALIST_TYPES = [
    'Physical Trainer',
    'Physiotherapist',
    'Nutritionist',
    'Sports Psychologist',
    'Strength & Conditioning Coach',
    'Recovery Specialist',
    'Performance Analyst',
    'Rehabilitation Specialist'
]

SPECIALIST_CERTIFICATIONS = [
    'FIFA Diploma',
    'UEFA Pro License',
    'NSCA-CSCS',
    'NASM-CPT',
    'Licensed Physiotherapist',
    'Registered Dietitian',
    'Sports Psychology Certification',
    'First Aid/CPR',
    'Other'
]

class SpecialistProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str
    name: str
    email: Optional[str] = None  # Only visible to admin
    specialist_type: Optional[str] = None  # From SPECIALIST_TYPES
    profile_picture: Optional[str] = None
    bio: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    phone: Optional[str] = None
    # Club registration fields
    club_name: Optional[str] = None
    division: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    certifications: Optional[Union[List[str], str]] = None
    years_experience: Optional[int] = None
    current_club: Optional[str] = None  # If working with a club
    hourly_rate: Optional[str] = None
    availability: Optional[str] = None  # e.g., "Full-time", "Part-time", "Freelance"
    services_offered: List[str] = []
    languages: List[str] = []
    specialist_sub_status: Optional[str] = None
    approved: bool = False
    verified: bool = False
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def strip_specialist_private_info(specialist_dict: dict) -> dict:
    """Remove private information from specialist data for non-admin users"""
    sanitized = specialist_dict.copy()
    sanitized.pop('email', None)
    sanitized.pop('phone', None)
    return sanitized


class SpecialistUpdate(BaseModel):
    model_config = ConfigDict(extra='ignore')
    name: Optional[str] = None
    specialist_type: Optional[str] = None
    profile_picture: Optional[str] = None
    bio: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    phone: Optional[str] = None
    # Club registration fields
    club_name: Optional[str] = None
    division: Optional[str] = None
    description: Optional[str] = None
    logo: Optional[str] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    facebook: Optional[str] = None
    linkedin: Optional[str] = None
    rep_first_name: Optional[str] = None
    rep_last_name: Optional[str] = None
    rep_role: Optional[str] = None
    rep_email: Optional[str] = None
    rep_phone: Optional[str] = None
    certifications: Optional[List[str]] = None
    years_experience: Optional[int] = None
    current_club: Optional[str] = None
    hourly_rate: Optional[str] = None
    availability: Optional[str] = None
    services_offered: Optional[List[str]] = None
    languages: Optional[List[str]] = None


# ============ OPPORTUNITY MODELS ============
class OpportunityCreate(BaseModel):
    position: Optional[str] = None
    positions: Optional[List[str]] = None
    country: Optional[str] = None
    league_level: str
    custom_league: Optional[str] = None
    salary_range: Optional[str] = None
    contract_duration: Optional[str] = None
    description: Optional[str] = None
    age_min: Optional[int] = None
    age_max: Optional[int] = None
    deadline: Optional[str] = None
    max_applicants: Optional[int] = None
    requirements: Optional[list] = None
    visibility: Optional[str] = "anonymous"

class Opportunity(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    club_id: Optional[str] = None
    club_name: Optional[str] = None
    club_country: Optional[str] = None
    position: Optional[str] = None
    positions: Optional[List[str]] = None
    country: Optional[str] = None
    league_level: Optional[str] = None
    salary_range: Optional[str] = None
    contract_duration: Optional[str] = None
    description: Optional[str] = None
    age_min: Optional[int] = None
    age_max: Optional[int] = None
    deadline: Optional[str] = None
    max_applicants: Optional[int] = None
    applicants_count: Optional[int] = 0

    @field_validator("age_min", "age_max", "max_applicants", mode="before")
    @classmethod
    def empty_string_to_none(cls, v):
        if v == "" or v is None:
            return None
        return v
    requirements: Optional[list] = None
    visibility: str = 'anonymous'
    status: Optional[str] = None
    admin_status: Optional[str] = None
    tier: Optional[str] = None
    credit_cost: Optional[int] = None
    admin_notes: Optional[str] = None
    public_feedback: Optional[str] = None
    approved_at: Optional[str] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: Optional[str] = None

# ============ APPLICATION MODELS ============
class ApplicationCreate(BaseModel):
    opportunity_id: str
    player_id: Optional[str] = None  # Academy submits on behalf of a specific player

class Application(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    opportunity_id: str
    player_id: str
    player_name: str
    club_id: str
    status: str = 'submitted'
    fit_score: Optional[int] = None
    fit_reasons: Optional[List[str]] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

class ApplicationStatusUpdate(BaseModel):
    status: Literal['submitted', 'viewed', 'shortlisted', 'rejected', 'accepted', 'under_review', 'interested', 'interview_requested', 'offer_received']

VALID_REJECTION_REASONS = {
    "position_not_needed", "squad_complete", "age_mismatch", "level_mismatch",
    "physical_mismatch", "foot_mismatch", "eligibility", "insufficient_video",
    "incomplete_profile", "availability_location", "opportunity_closed", "other"
}
VALID_REJECTION_TIPS = {"add_video", "complete_profile", "keep_updated", "apply_others"}

class RejectionFeedbackCreate(BaseModel):
    reasons: List[str]
    tips: Optional[List[str]] = []
    message: Optional[str] = None
    other_text: Optional[str] = None

# ============ FAVORITE MODELS ============
class FavoriteCreate(BaseModel):
    player_id: str

class Favorite(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    club_id: str
    player_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

# ============ ADMIN MODELS ============
class AdminStats(BaseModel):
    total_players: int
    total_clubs: int
    total_federations: int = 0
    total_agents: int = 0
    total_specialists: int = 0
    total_applications: int
    pending_approvals: int

class UserApproval(BaseModel):
    user_id: Optional[str] = None
    approved: bool


# ============ MASTERCLASS MODELS ============
MASTERCLASS_CATEGORIES = [
    'medical_recovery',
    'pro_masterclass',
    'college_tips',
    'fitness_conditioning',
    'mental_performance'
]

MASTERCLASS_DIFFICULTIES = ['beginner', 'intermediate', 'advanced']

MASTERCLASS_SUBCATEGORIES = {
    'medical_recovery': ['ACL Recovery', 'Ankle Sprain', 'Hamstring Injury', 'Knee Injury', 'Muscle Recovery', 'General Rehabilitation'],
    'pro_masterclass': ['Goalkeeper', 'Defender', 'Midfielder', 'Striker', 'Winger', 'General Skills'],
    'college_tips': ['Recruitment Process', 'Academic Balance', 'Showcase Events', 'Communication with Coaches', 'Scholarship Tips'],
    'fitness_conditioning': ['Speed Training', 'Strength Training', 'Endurance', 'Flexibility', 'Nutrition'],
    'mental_performance': ['Pre-Match Preparation', 'Dealing with Pressure', 'Confidence Building', 'Recovery Mindset', 'Goal Setting']
}

class MasterclassCreate(BaseModel):
    title: str
    description: str
    category: str  # One of MASTERCLASS_CATEGORIES
    subcategory: Optional[str] = None
    difficulty: str = 'beginner'  # beginner, intermediate, advanced
    duration_minutes: int = 10
    thumbnail: Optional[str] = None
    video_url: Optional[str] = None  # YouTube/Vimeo URL
    content: Optional[str] = None  # Rich text/markdown content
    author_name: str  # e.g., "Cristiano Ronaldo" or "Coach John Smith"
    author_credentials: Optional[str] = None  # e.g., "Former Real Madrid Player"
    author_image: Optional[str] = None
    tags: List[str] = []
    featured: bool = False

class MasterclassUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty: Optional[str] = None
    duration_minutes: Optional[int] = None
    thumbnail: Optional[str] = None
    video_url: Optional[str] = None
    content: Optional[str] = None
    author_name: Optional[str] = None
    author_credentials: Optional[str] = None
    author_image: Optional[str] = None
    tags: Optional[List[str]] = None
    featured: Optional[bool] = None
    published: Optional[bool] = None

class MasterclassComment(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    masterclass_id: str
    user_id: str
    user_name: str
    user_role: str
    content: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


# ============ AUTH UTILITIES ============
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))

def create_token(user_id: str, email: str, role: str) -> str:
    payload = {
        'user_id': user_id,
        'email': email,
        'role': role,
        'exp': datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)):
    try:
        token = credentials.credentials
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

# ============ AUTH ENDPOINTS ============
@api_router.post("/auth/register", response_model=AuthResponse)
@limiter.limit("5/minute")
async def register(request: Request, user: UserRegister, background_tasks: BackgroundTasks):
    existing = await db.users.find_one({"email": user.email}, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    
    user_id = str(uuid.uuid4())
    hashed_pw = hash_password(user.password)
    
    user_doc = {
        "id": user_id,
        "email": user.email,
        "password": hashed_pw,
        "role": user.role,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(user_doc)
    
    if user.role == 'player':
        # Minor detection based on date of birth
        is_minor = False
        if user.date_of_birth:
            try:
                from datetime import date
                dob = datetime.strptime(user.date_of_birth, "%Y-%m-%d").date()
                today = date.today()
                computed_age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
                is_minor = computed_age < 18
            except Exception:
                is_minor = False
        
        if is_minor and not user.parental_consent:
            await db.users.delete_one({"user_id": user_id})
            raise HTTPException(
                status_code=400,
                detail="Players under 18 must confirm parental or legal guardian consent to register."
            )
        
        player_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "is_minor": is_minor,
            "parental_consent": user.parental_consent if is_minor else None,
            "date_of_birth": user.date_of_birth,
            "age": computed_age if user.date_of_birth else None,
            "residence_country": user.residence_country,
            "gender": user.gender,
            "nationality": user.nationality,
            "nationality_2": user.nationality_2,
            "position": user.position,
            "secondary_position": user.secondary_position,
            "looking_for": user.looking_for or [],
            "playing_level": user.playing_level,
            "height": user.height,
            "weight": user.weight,
            "preferred_foot": user.preferred_foot,
            "highlight_video": user.highlight_video,
            "full_game_videos": user.full_game_videos or [],
            "phone": user.phone,
            "profile_status": "incomplete",
        }
        # Validate highlight video if provided
        if user.highlight_video and not validate_video_url(user.highlight_video):
            raise HTTPException(status_code=400, detail="Please enter a valid YouTube or Vimeo link for your highlight video.")
        
        await db.players.insert_one(player_doc)

        # Grant welcome credits
        await add_credits(user_id, 5, "welcome_bonus", "Welcome bonus — thanks for joining SoccerMatch!")

        # Generate referral code AFTER insert
        import secrets as sec
        referral_code = sec.token_hex(6).upper()
        await db.players.update_one({"user_id": user_id}, {"$set": {"referral_code": referral_code}})
        
        # Process referral if ref code provided
        if user.referral_code:
            referrer = await db.players.find_one({"referral_code": user.referral_code}, {"_id": 0})
            if referrer and referrer["user_id"] != user_id:
                await db.referrals.insert_one({
                    "referrer_id": referrer["user_id"],
                    "referred_id": user_id,
                    "verified": False,
                    "created_at": datetime.now(timezone.utc).isoformat()
                })
        try:
            import secrets
            token = secrets.token_urlsafe(32)
            await db.users.update_one({"id": user_id}, {"$set": {"email_verification_token": token, "email_verified": False}})
            verification_link = f"https://www.soccermatch.app/verify-email/{token}"
            await send_player_welcome(user.email, user.name, verification_link)
        except Exception as e:
            print(f"Welcome email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "player")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'federation':
        federation_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "federation_type": user.federation_type,
            "primary_objective": user.primary_objective,
            "age_categories": user.age_categories or [],
            "eligible_nationalities": user.eligible_nationalities or [],
            "logo": user.logo,
            "description": user.description,
            "website": user.website,
            "instagram": user.instagram,
            "facebook": user.facebook,
            "linkedin": user.linkedin,
            "rep_first_name": user.rep_first_name,
            "rep_last_name": user.rep_last_name,
            "rep_role": user.rep_role,
            "rep_email": user.rep_email,
            "rep_phone": user.rep_phone,
            "discovery_call_status": "Not Contacted",
        }
        await db.federations.insert_one(federation_doc)
        try:
            await send_org_application_received(user.email, user.name, "federation")
        except Exception as e:
            print(f"Email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "federation")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'academy':
        academy_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "city": getattr(user, 'city', None),
            "logo": user.logo,
            "description": user.description,
            "website": user.website,
            "instagram": user.instagram,
            "facebook": user.facebook,
            "linkedin": user.linkedin,
            "rep_first_name": user.rep_first_name,
            "rep_last_name": user.rep_last_name,
            "rep_role": user.rep_role,
            "rep_email": user.rep_email,
            "rep_phone": user.rep_phone,
            "discovery_call_status": "Not Contacted",
        }
        await db.academies.insert_one(academy_doc)
        try:
            await send_org_application_received(user.email, user.name, "academy")
        except Exception as e:
            print(f"Email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "academy")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'agent':
        agent_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "license_type": user.license_type,
            "licensing_authority": user.licensing_authority,
            "license_number": user.license_number,
            "license_document": user.license_document,
            "agency_name": user.agency_name,
            "agency_logo": user.agency_logo,
            "website": user.website,
            "instagram": user.instagram,
            "linkedin": user.linkedin,
            "bio": user.bio,
            "experience": user.experience,
            "primary_market": user.primary_market,
            "regions": user.regions or [],
            "phone": user.phone,
            "discovery_call_status": "Not Contacted",
        }
        await db.agents.insert_one(agent_doc)
        try:
            await send_org_application_received(user.email, user.name, "agent")
        except Exception as e:
            print(f"Email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "agent")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'analyst':
        analyst_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "certified_analyst": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "analyst_type": user.analyst_type,
            "experience": user.experience,
            "bio": user.bio,
            "certifications": user.certifications,
            "current_organization": user.current_organization,
            "website": user.website,
            "linkedin": user.linkedin,
            "badges": [],
        }
        await db.analysts.insert_one(analyst_doc)
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "analyst")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'specialist':
        specialist_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "specialist_type": user.specialist_type,
            "experience": user.experience,
            "bio": user.bio,
            "current_organization": user.current_organization,
            "org_type": user.org_type,
            "certifications": user.certifications,
            "website": user.website,
            "instagram": user.instagram,
            "linkedin": user.linkedin,
            "facebook": user.facebook,
            "phone": user.phone,
            "discovery_call_status": "Not Contacted",
        }
        await db.specialists.insert_one(specialist_doc)
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "specialist")
        except Exception as e:
            print(f"Admin notification error: {e}")
    elif user.role == 'college_agency':
        agency_doc = {
            "user_id": user_id,
            "name": user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "city": getattr(user, 'city', None),
            "description": user.description,
            "website": user.website,
            "instagram": user.instagram,
            "facebook": user.facebook,
            "linkedin": user.linkedin,
            "rep_first_name": user.rep_first_name,
            "rep_last_name": user.rep_last_name,
            "rep_role": user.rep_role,
            "rep_email": user.rep_email,
            "rep_phone": user.rep_phone,
            "discovery_call_status": "Not Contacted",
        }
        await db.college_agencies.insert_one(agency_doc)
        try:
            await send_org_application_received(user.rep_email or user.email, user.name, "college agency")
        except Exception as e:
            print(f"Email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.name, "college_agency")
        except Exception as e:
            print(f"Admin notification error: {e}")
    else:  # club, college, academy, agent (catch-all)
        club_doc = {
            "user_id": user_id,
            "name": user.club_name or user.name,
            "email": user.email,
            "approved": False,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "country": user.country,
            "league": user.league,
            "division": user.division,
            "playing_level": user.playing_level,
            "description": user.description,
            "logo": user.logo,
            "website": user.website,
            "instagram": user.instagram,
            "facebook": user.facebook,
            "linkedin": user.linkedin,
            "rep_first_name": user.rep_first_name,
            "rep_last_name": user.rep_last_name,
            "rep_role": user.rep_role,
            "rep_email": user.rep_email,
            "rep_phone": user.rep_phone,
            "discovery_call_status": "Not Contacted",
            "recommended_tier": user.playing_level,
        }
        await db.clubs.insert_one(club_doc)
        try:
            await send_org_application_received(user.rep_email or user.email, user.club_name or user.name, "club")
        except Exception as e:
            print(f"Email error: {e}")
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(send_admin_new_user_pending, admin_email, user.club_name or user.name, user.role)
        except Exception as e:
            print(f"Admin notification error: {e}")

    token = create_token(user_id, user.email, user.role)
    return AuthResponse(token=token, role=user.role, user_id=user_id, email=user.email, name=getattr(user, "name", None) or getattr(user, "club_name", None) or getattr(user, "rep_first_name", None))

@api_router.post("/auth/login", response_model=AuthResponse)
@limiter.limit("10/minute")
async def login(request: Request, credentials: UserLogin):
    user = await db.users.find_one({"email": credentials.email}, {"_id": 0})
    if not user or not verify_password(credentials.password, user.get('password_hash', user.get('password', ''))):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    user_id = user.get('user_id', user.get('id'))
    
    account_status = user.get("account_status")
    if account_status == "banned":
        raise HTTPException(status_code=403, detail="This account has been permanently banned.")
    if account_status == "suspended":
        raise HTTPException(status_code=403, detail="This account has been suspended. Please contact contact@soccermatch.ca for assistance.")
    
    # Check if club or college is pending review
    if user['role'] in ['club', 'college', 'agent', 'federation', 'specialist', 'academy', 'college_agency']:
        club = await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
        college = await db.colleges.find_one({"user_id": user_id}, {"_id": 0}) if not club else None
        agent = await db.agents.find_one({"user_id": user_id}, {"_id": 0}) if not club and not college else None
        federation = await db.federations.find_one({"user_id": user_id}, {"_id": 0}) if not club and not college and not agent else None
        specialist = await db.specialists.find_one({"user_id": user_id}, {"_id": 0}) if not club and not college and not agent and not federation else None
        academy = await db.academies.find_one({"user_id": user_id}, {"_id": 0}) if not club and not college and not agent and not federation and not specialist else None
        college_agency_org = await db.college_agencies.find_one({"user_id": user_id}, {"_id": 0}) if not club and not college and not agent and not federation and not specialist and not academy else None
        org = club or college or agent or federation or specialist or academy or college_agency_org
        if org and org.get('status') == 'pending' and not org.get('approved', False):
            raise HTTPException(status_code=403, detail=f"PENDING_REVIEW:{user['role']}")
    
    token = create_token(user_id, user['email'], user['role'])
    # Look up name from role-specific collection
    role = user['role']
    profile_name = None
    if role == 'player':
        p = await db.players.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role in ['club', 'college', 'analyst']:
        p = await db.clubs.find_one({"user_id": user_id}, {"_id": 0, "name": 1}) or await db.colleges.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role == 'agent':
        p = await db.agents.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role == 'federation':
        p = await db.federations.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role == 'specialist':
        p = await db.specialists.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role == 'academy':
        p = await db.academies.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    elif role == 'college_agency':
        p = await db.college_agencies.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        profile_name = p.get("name") if p else None
    return AuthResponse(token=token, role=user['role'], user_id=user_id, email=user['email'], name=profile_name)

@api_router.post("/auth/refresh")
async def refresh_token(request: Request):
    """Get a new access token using a refresh token"""
    body = await request.json()
    refresh_token = body.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=400, detail="Refresh token required")
    try:
        payload = jwt.decode(refresh_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user_id = payload["user_id"]
        email = payload["email"]
        role = payload["role"]
        new_access_token = create_token(user_id, email, role)
        new_refresh_token = create_refresh_token(user_id, email, role)
        return {
            "token": new_access_token,
            "refresh_token": new_refresh_token,
            "role": role,
            "user_id": user_id,
            "email": email
        }
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Refresh token expired - please login again")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

@api_router.post("/auth/admin/login", response_model=AuthResponse)
async def admin_login(credentials: UserLogin):
    admin_email = os.environ.get('ADMIN_EMAIL')
    admin_password = os.environ.get('ADMIN_PASSWORD')
    if credentials.email == admin_email and credentials.password == admin_password:
        user_id = "admin-001"
        token = create_token(user_id, credentials.email, 'admin')
        return AuthResponse(token=token, role='admin', user_id=user_id, email=credentials.email, name='Admin')
    raise HTTPException(status_code=401, detail="Invalid admin credentials")

# ============ PLAYER ENDPOINTS ============
@api_router.get("/player/profile", response_model=PlayerProfile)
async def get_player_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Profile not found")
    # Auto-compute age from DOB if not stored or if stale
    if player.get("date_of_birth") and not player.get("age"):
        try:
            from datetime import date
            dob = datetime.strptime(player["date_of_birth"], "%Y-%m-%d").date()
            today = date.today()
            computed = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            player["age"] = computed
            await db.players.update_one({"user_id": current_user['user_id']}, {"$set": {"age": computed}})
        except Exception:
            pass
    return PlayerProfile(**player)

@api_router.put("/player/profile", response_model=PlayerProfile)
async def update_player_profile(update: PlayerUpdate, background_tasks: BackgroundTasks, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None or isinstance(v, bool)}
    
    # Validate highlight video URL
    if 'highlight_video' in update_data and update_data['highlight_video']:
        import re
        video_url = update_data['highlight_video']
        youtube_pattern = r'(https?://)?(www\.)?(youtube\.com/watch\?v=|youtu\.be/|youtube\.com/embed/)[a-zA-Z0-9_-]{11}'
        vimeo_pattern = r'(https?://)?(www\.)?vimeo\.com/[0-9]+'
        if not re.search(youtube_pattern, video_url) and not re.search(vimeo_pattern, video_url):
            raise HTTPException(status_code=400, detail="Please enter a valid YouTube or Vimeo link for your highlight video.")

    # Check if highlight_video is being updated - trigger auto analysis
    trigger_analysis = False
    if 'highlight_video' in update_data and update_data['highlight_video']:
        # Check if it's a new or changed video URL
        player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        if player and player.get('highlight_video') != update_data['highlight_video']:
            trigger_analysis = True
    
    if update_data:
        await db.players.update_one({"user_id": current_user["user_id"]}, {"$set": update_data})
    
    # Recalculate profile completion after update
    try:
        updated_player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        if updated_player:
            completion = calculate_profile_completion(updated_player)
            await db.players.update_one(
                {"user_id": current_user["user_id"]},
                {"$set": {
                    "profile_status": completion["status"],
                    "completion_score": completion["completion_score"]
                }}
            )
            # Auto-grant profile completion reward
            if completion["status"] == "complete" or completion["completion_score"] >= 100:
                try:
                    await grant_reward(current_user["user_id"], "profile_completion")
                except Exception:
                    pass
    except Exception as e:
        print(f"Completion calc error: {e}")
    
    # Auto-grant highlights reward if video uploaded
    if 'highlight_video' in update_data and update_data['highlight_video']:
        try:
            granted = await grant_reward(current_user["user_id"], "highlights_uploaded")
            if granted:
                # Notify admin to review
                await create_notification(
                    "admin-001",
                    "highlight_review",
                    f"Player uploaded a highlight video - review and revoke if fake",
                    {
                        "player_id": current_user["user_id"],
                        "video_url": update_data['highlight_video'],
                        "action": "revoke_highlight_credit"
                    }
                )
        except Exception:
            pass
    
    # Trigger background video analysis if video URL changed
    if trigger_analysis:
        background_tasks.add_task(
            run_video_analysis_background,
            current_user['user_id'],
            update_data['highlight_video']
        )
    
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return PlayerProfile(**player)


# ============ VIDEO ANALYSIS ENDPOINTS ============

async def run_video_analysis_background(player_id: str, video_url: str):
    """Background task to run video analysis"""
    try:
        # Mark analysis as in progress
        await db.video_analyses.update_one(
            {"player_id": player_id},
            {"$set": {
                "status": "analyzing",
                "video_url": video_url,
                "started_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        # Run the analysis
        result = await analyze_highlight_video(video_url, player_id)
        
        if result["success"]:
            # Calculate overall score
            overall_score = calculate_overall_score(result["analysis"])
            
            # Store results
            await db.video_analyses.update_one(
                {"player_id": player_id},
                {"$set": {
                    "status": "completed",
                    "analysis_id": result["analysis_id"],
                    "video_url": video_url,
                    "analysis": result["analysis"],
                    "overall_score": overall_score,
                    "analyzed_at": result["analyzed_at"],
                    "error": None
                }}
            )
            
            # Update player profile with overall score
            await db.players.update_one(
                {"user_id": player_id},
                {"$set": {"video_analysis_score": overall_score}}
            )
        else:
            await db.video_analyses.update_one(
                {"player_id": player_id},
                {"$set": {
                    "status": "failed",
                    "error": result.get("error", "Analysis failed"),
                    "analyzed_at": datetime.now(timezone.utc).isoformat()
                }}
            )
    except Exception as e:
        await db.video_analyses.update_one(
            {"player_id": player_id},
            {"$set": {
                "status": "failed",
                "error": str(e),
                "analyzed_at": datetime.now(timezone.utc).isoformat()
            }}
        )


@api_router.post("/player/video-analysis/trigger")
async def trigger_video_analysis(background_tasks: BackgroundTasks, current_user: dict = Depends(get_current_user)):
    """Manually trigger video analysis for the current player"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    video_url = player.get('highlight_video')
    if not video_url:
        raise HTTPException(status_code=400, detail="No highlight video URL set in profile")
    
    # Check if analysis is already in progress
    existing = await db.video_analyses.find_one({"player_id": current_user['user_id']})
    if existing and existing.get('status') == 'analyzing':
        return {"message": "Analysis already in progress", "status": "analyzing"}
    
    # Start background analysis
    background_tasks.add_task(
        run_video_analysis_background,
        current_user['user_id'],
        video_url
    )
    
    return {"message": "Video analysis started", "status": "analyzing"}


@api_router.get("/player/video-analysis")
async def get_video_analysis(current_user: dict = Depends(get_current_user)):
    """Get video analysis results for the current player"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    analysis = await db.video_analyses.find_one(
        {"player_id": current_user['user_id']},
        {"_id": 0}
    )
    
    if not analysis:
        return {"status": "not_analyzed", "message": "No video analysis available"}
    
    return analysis


@api_router.get("/player/video-analysis/status")
async def get_video_analysis_status(current_user: dict = Depends(get_current_user)):
    """Get video analysis status for the current player"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    analysis = await db.video_analyses.find_one(
        {"player_id": current_user['user_id']},
        {"_id": 0, "status": 1, "error": 1, "analyzed_at": 1}
    )
    
    if not analysis:
        return {"status": "not_analyzed"}
    
    return {
        "status": analysis.get("status", "unknown"),
        "error": analysis.get("error"),
        "analyzed_at": analysis.get("analyzed_at")
    }


@api_router.get("/players/{player_id}/video-analysis")
async def get_player_video_analysis_public(player_id: str, current_user: dict = Depends(get_current_user)):
    """Get video analysis for any player (clubs/federations/admins can view)"""
    if current_user['role'] not in ['club', 'federation', 'admin', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")

    analysis = await db.video_analyses.find_one(
        {"player_id": player_id, "status": "completed"},
        {"_id": 0}
    )
    
    if not analysis:
        return {"status": "not_analyzed", "message": "No video analysis available for this player"}
    
    return analysis


# ============ VIDEO UPLOAD ENDPOINTS ============

MAX_VIDEO_SIZE = 100 * 1024 * 1024  # 100MB limit

async def run_uploaded_video_analysis(analysis_id: str, video_path: str, uploader_id: str, uploader_role: str, player_id: str = None):
    """Background task to analyze an uploaded video"""
    try:
        # Update status to analyzing
        await db.uploaded_video_analyses.update_one(
            {"analysis_id": analysis_id},
            {"$set": {"status": "analyzing", "started_at": datetime.now(timezone.utc).isoformat()}}
        )
        
        # Check file exists
        if not os.path.exists(video_path):
            raise Exception("Video file not found")
        
        # Analyze with Gemini
        result = await analyze_video_with_gemini(video_path)
        
        if result["success"]:
            overall_score = calculate_overall_score(result["analysis"])
            
            await db.uploaded_video_analyses.update_one(
                {"analysis_id": analysis_id},
                {"$set": {
                    "status": "completed",
                    "analysis": result["analysis"],
                    "overall_score": overall_score,
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "error": None
                }}
            )
            
            # If this is a player analyzing their own video, update their profile score
            if uploader_role == 'player' and not player_id:
                await db.players.update_one(
                    {"user_id": uploader_id},
                    {"$set": {"video_analysis_score": overall_score}}
                )
        else:
            await db.uploaded_video_analyses.update_one(
                {"analysis_id": analysis_id},
                {"$set": {
                    "status": "failed",
                    "error": result.get("error", "Analysis failed"),
                    "completed_at": datetime.now(timezone.utc).isoformat()
                }}
            )
    except Exception as e:
        await db.uploaded_video_analyses.update_one(
            {"analysis_id": analysis_id},
            {"$set": {
                "status": "failed",
                "error": str(e),
                "completed_at": datetime.now(timezone.utc).isoformat()
            }}
        )


@api_router.post("/video-upload/analyze")
async def upload_and_analyze_video(
    background_tasks: BackgroundTasks,
    video: UploadFile = File(...),
    player_id: Optional[str] = Form(None),
    video_title: Optional[str] = Form(None),
    current_user: dict = Depends(get_current_user)
):
    """
    Upload a video for AI analysis.
    - Players can upload their own highlight videos
    - Clubs/Federations can upload videos for any player they're scouting
    """
    # Validate file type
    content_type = video.content_type or ''
    
    if not any(t in content_type for t in ['video/', 'application/octet-stream']):
        raise HTTPException(status_code=400, detail="File must be a video (MP4, WebM, MOV, AVI)")
    
    # Check file size by reading chunks
    file_size = 0
    chunks = []
    while True:
        chunk = await video.read(1024 * 1024)  # Read 1MB at a time
        if not chunk:
            break
        chunks.append(chunk)
        file_size += len(chunk)
        if file_size > MAX_VIDEO_SIZE:
            raise HTTPException(status_code=400, detail=f"Video must be under {MAX_VIDEO_SIZE // (1024*1024)}MB")
    
    # Generate unique filename
    analysis_id = str(uuid.uuid4())
    file_ext = video.filename.split('.')[-1] if '.' in video.filename else 'mp4'
    filename = f"{analysis_id}.{file_ext}"
    file_path = str(UPLOADS_DIR / filename)
    
    # Save file
    with open(file_path, 'wb') as f:
        for chunk in chunks:
            f.write(chunk)
    
    # Determine target player
    target_player_id = player_id if current_user['role'] in ['club', 'federation', 'admin'] and player_id else None
    if current_user['role'] == 'player':
        target_player_id = None  # Player is analyzing their own video
    
    # Create analysis record
    analysis_record = {
        "analysis_id": analysis_id,
        "uploader_id": current_user['user_id'],
        "uploader_role": current_user['role'],
        "player_id": target_player_id,
        "video_title": video_title or video.filename,
        "video_path": file_path,
        "video_filename": filename,
        "file_size": file_size,
        "status": "uploaded",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.uploaded_video_analyses.insert_one(analysis_record)
    analysis_record.pop('_id', None)
    
    # Start background analysis
    background_tasks.add_task(
        run_uploaded_video_analysis,
        analysis_id,
        file_path,
        current_user['user_id'],
        current_user['role'],
        target_player_id
    )
    
    return {
        "message": "Video uploaded successfully. Analysis started.",
        "analysis_id": analysis_id,
        "status": "analyzing"
    }


@api_router.get("/video-upload/analyses")
async def get_uploaded_analyses(current_user: dict = Depends(get_current_user)):
    """Get all video analyses uploaded by the current user"""
    query = {"uploader_id": current_user['user_id']}
    analyses = await db.uploaded_video_analyses.find(query, {"_id": 0}).sort("created_at", -1).to_list(50)
    return analyses


@api_router.get("/video-upload/analysis/{analysis_id}")
async def get_uploaded_analysis(analysis_id: str, current_user: dict = Depends(get_current_user)):
    """Get a specific uploaded video analysis"""
    analysis = await db.uploaded_video_analyses.find_one(
        {"analysis_id": analysis_id},
        {"_id": 0}
    )
    
    if not analysis:
        raise HTTPException(status_code=404, detail="Analysis not found")
    
    # Check access - owner or admin
    if analysis['uploader_id'] != current_user['user_id'] and current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not authorized to view this analysis")
    
    return analysis


@api_router.delete("/video-upload/analysis/{analysis_id}")
async def delete_uploaded_analysis(analysis_id: str, current_user: dict = Depends(get_current_user)):
    """Delete an uploaded video analysis"""
    analysis = await db.uploaded_video_analyses.find_one({"analysis_id": analysis_id})
    
    if not analysis:
        raise HTTPException(status_code=404, detail="Analysis not found")
    
    # Check access - owner or admin
    if analysis['uploader_id'] != current_user['user_id'] and current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not authorized to delete this analysis")
    
    # Delete video file
    try:
        if analysis.get('video_path') and os.path.exists(analysis['video_path']):
            os.remove(analysis['video_path'])
    except Exception:
        pass
    
    # Delete record
    await db.uploaded_video_analyses.delete_one({"analysis_id": analysis_id})
    
    return {"message": "Analysis deleted successfully"}


# ============ MASTERCLASS ENDPOINTS ============

@api_router.get("/masterclass/categories")
async def get_masterclass_categories():
    """Get all masterclass categories and subcategories"""
    return {
        "categories": MASTERCLASS_CATEGORIES,
        "subcategories": MASTERCLASS_SUBCATEGORIES,
        "difficulties": MASTERCLASS_DIFFICULTIES
    }


@api_router.get("/masterclass")
async def get_masterclasses(
    category: Optional[str] = None,
    subcategory: Optional[str] = None,
    difficulty: Optional[str] = None,
    search: Optional[str] = None,
    featured: Optional[bool] = None,
    limit: int = 50
):
    """Get all published masterclasses with optional filters"""
    query = {"status": "published"}
    
    if category:
        query["category"] = category
    if subcategory:
        query["subcategory"] = subcategory
    if difficulty:
        query["difficulty"] = difficulty
    if featured is not None:
        query["featured"] = featured
    if search:
        query["$or"] = [
            {"title": {"$regex": search, "$options": "i"}},
            {"description": {"$regex": search, "$options": "i"}},
            {"tags": {"$in": [search.lower()]}},
            {"author_name": {"$regex": search, "$options": "i"}}
        ]
    
    masterclasses = await db.masterclasses.find(query, {"_id": 0}).sort("created_at", -1).to_list(limit)
    return masterclasses


@api_router.get("/masterclass/{masterclass_id}")
async def get_masterclass(masterclass_id: str):
    """Get a single masterclass by ID"""
    masterclass = await db.masterclasses.find_one(
        {"id": masterclass_id, "status": "published"},
        {"_id": 0}
    )
    if not masterclass:
        raise HTTPException(status_code=404, detail="Masterclass not found")
    
    # Increment view count
    await db.masterclasses.update_one(
        {"id": masterclass_id},
        {"$inc": {"views": 1}}
    )
    
    return masterclass


@api_router.post("/admin/masterclass")
async def create_masterclass(masterclass: MasterclassCreate, current_user: dict = Depends(get_current_user)):
    """Create a new masterclass (admin only)"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Admin access required")
    
    if masterclass.category not in MASTERCLASS_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category. Must be one of: {MASTERCLASS_CATEGORIES}")
    
    masterclass_doc = {
        "id": str(uuid.uuid4()),
        **masterclass.model_dump(),
        "published": True,
        "status": "published",
        "views": 0,
        "bookmarks_count": 0,
        "comments_count": 0,
        "created_by": current_user['user_id'],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.masterclasses.insert_one(masterclass_doc)
    masterclass_doc.pop('_id', None)
    return masterclass_doc


@api_router.put("/admin/masterclass/{masterclass_id}")
async def update_masterclass(masterclass_id: str, update: MasterclassUpdate, current_user: dict = Depends(get_current_user)):
    """Update a masterclass (admin only)"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Admin access required")
    
    existing = await db.masterclasses.find_one({"id": masterclass_id})
    if not existing:
        raise HTTPException(status_code=404, detail="Masterclass not found")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    if "published" in update_data:
        update_data["status"] = "published" if update_data["published"] else "draft"

    await db.masterclasses.update_one({"id": masterclass_id}, {"$set": update_data})
    
    updated = await db.masterclasses.find_one({"id": masterclass_id}, {"_id": 0})
    return updated


@api_router.delete("/admin/masterclass/{masterclass_id}")
async def delete_masterclass(masterclass_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a masterclass (admin only)"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Admin access required")
    
    result = await db.masterclasses.delete_one({"id": masterclass_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Masterclass not found")
    
    # Also delete related bookmarks and comments
    await db.masterclass_bookmarks.delete_many({"masterclass_id": masterclass_id})
    await db.masterclass_comments.delete_many({"masterclass_id": masterclass_id})
    
    return {"message": "Masterclass deleted"}


@api_router.get("/admin/masterclass")
async def get_all_masterclasses_admin(current_user: dict = Depends(get_current_user)):
    """Get all masterclasses including unpublished (admin only)"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Admin access required")
    
    masterclasses = await db.masterclasses.find({}, {"_id": 0}).sort("created_at", -1).to_list(200)
    return masterclasses


# Bookmarks
@api_router.post("/masterclass/{masterclass_id}/bookmark")
async def bookmark_masterclass(masterclass_id: str, current_user: dict = Depends(get_current_user)):
    """Bookmark a masterclass"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Only players can bookmark masterclasses")
    
    masterclass = await db.masterclasses.find_one({"id": masterclass_id, "status": "published"})
    if not masterclass:
        raise HTTPException(status_code=404, detail="Masterclass not found")
    
    existing = await db.masterclass_bookmarks.find_one({
        "masterclass_id": masterclass_id,
        "user_id": current_user['user_id']
    })
    
    if existing:
        return {"message": "Already bookmarked"}
    
    await db.masterclass_bookmarks.insert_one({
        "id": str(uuid.uuid4()),
        "masterclass_id": masterclass_id,
        "user_id": current_user['user_id'],
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    await db.masterclasses.update_one({"id": masterclass_id}, {"$inc": {"bookmarks_count": 1}})
    
    return {"message": "Bookmarked successfully"}


@api_router.delete("/masterclass/{masterclass_id}/bookmark")
async def remove_bookmark(masterclass_id: str, current_user: dict = Depends(get_current_user)):
    """Remove a bookmark"""
    result = await db.masterclass_bookmarks.delete_one({
        "masterclass_id": masterclass_id,
        "user_id": current_user['user_id']
    })
    
    if result.deleted_count > 0:
        await db.masterclasses.update_one({"id": masterclass_id}, {"$inc": {"bookmarks_count": -1}})
    
    return {"message": "Bookmark removed"}


@api_router.get("/masterclass/user/bookmarks")
async def get_user_bookmarks(current_user: dict = Depends(get_current_user)):
    """Get user's bookmarked masterclasses"""
    bookmarks = await db.masterclass_bookmarks.find(
        {"user_id": current_user['user_id']},
        {"_id": 0}
    ).to_list(100)
    
    masterclass_ids = [b['masterclass_id'] for b in bookmarks]
    
    masterclasses = await db.masterclasses.find(
        {"id": {"$in": masterclass_ids}, "status": "published"},
        {"_id": 0}
    ).to_list(100)
    
    return masterclasses


# Comments
@api_router.post("/masterclass/{masterclass_id}/comments")
async def add_comment(masterclass_id: str, content: dict, current_user: dict = Depends(get_current_user)):
    """Add a comment to a masterclass"""
    masterclass = await db.masterclasses.find_one({"id": masterclass_id, "status": "published"})
    if not masterclass:
        raise HTTPException(status_code=404, detail="Masterclass not found")
    
    comment_text = content.get('content', '').strip()
    if not comment_text:
        raise HTTPException(status_code=400, detail="Comment content is required")
    
    # Get user name
    user_name = "Anonymous"
    if current_user['role'] == 'player':
        player = await db.players.find_one({"user_id": current_user['user_id']})
        if player:
            user_name = player.get('name', 'Anonymous')
    elif current_user['role'] == 'admin':
        user_name = "Admin"
    
    comment_doc = {
        "id": str(uuid.uuid4()),
        "masterclass_id": masterclass_id,
        "user_id": current_user['user_id'],
        "user_name": user_name,
        "user_role": current_user['role'],
        "content": comment_text,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.masterclass_comments.insert_one(comment_doc)
    comment_doc.pop('_id', None)
    
    await db.masterclasses.update_one({"id": masterclass_id}, {"$inc": {"comments_count": 1}})
    
    return comment_doc


@api_router.get("/masterclass/{masterclass_id}/comments")
async def get_comments(masterclass_id: str, limit: int = 50):
    """Get comments for a masterclass"""
    comments = await db.masterclass_comments.find(
        {"masterclass_id": masterclass_id},
        {"_id": 0}
    ).sort("created_at", -1).to_list(limit)
    
    return comments


@api_router.delete("/masterclass/{masterclass_id}/comments/{comment_id}")
async def delete_comment(masterclass_id: str, comment_id: str, current_user: dict = Depends(get_current_user)):
    """Delete a comment (owner or admin)"""
    comment = await db.masterclass_comments.find_one({"id": comment_id, "masterclass_id": masterclass_id})
    
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")
    
    if comment['user_id'] != current_user['user_id'] and current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not authorized to delete this comment")
    
    await db.masterclass_comments.delete_one({"id": comment_id})
    await db.masterclasses.update_one({"id": masterclass_id}, {"$inc": {"comments_count": -1}})
    
    return {"message": "Comment deleted"}


async def auto_close_expired_opportunities(db):
    now = datetime.now(timezone.utc).isoformat()[:10]  # YYYY-MM-DD

    # Close opportunities past their deadline
    await db.opportunities.update_many(
        {"deadline": {"$lt": now, "$ne": None}, "status": "published"},
        {"$set": {"status": "closed"}}
    )

    # Close opportunities that have reached their applicant cap
    published = await db.opportunities.find(
        {"status": "published", "max_applicants": {"$ne": None}},
        {"_id": 0, "id": 1, "max_applicants": 1}
    ).to_list(1000)
    for opp in published:
        count = await db.applications.count_documents({"opportunity_id": opp["id"]})
        if count >= opp["max_applicants"]:
            await db.opportunities.update_one(
                {"id": opp["id"]},
                {"$set": {"status": "filled"}}
            )

@api_router.get("/opportunities/count")
async def count_opportunities(
    current_user: dict = Depends(get_current_user),
    country: Optional[str] = None,
    position: Optional[str] = None,
    league: Optional[str] = None,
):
    query = {"status": {"$in": ["published", "filled"]}}
    if country:
        query["$or"] = [{"country": country}, {"club_country": country}]
    if position:
        query["position"] = position
    if league:
        query["league_level"] = league
    total = await db.opportunities.count_documents(query)
    return {"total": total, "pages": max(1, (total + 4) // 5)}

@api_router.get("/opportunities/filters")
async def get_opportunity_filters(current_user: dict = Depends(get_current_user)):
    query = {"status": {"$in": ["published", "filled"]}}
    c1 = await db.opportunities.distinct("country", query)
    c2 = await db.opportunities.distinct("club_country", query)
    countries = sorted(set(filter(None, c1 + c2)))
    positions = sorted(set(filter(None, await db.opportunities.distinct("position", query))))
    leagues   = sorted(set(filter(None, await db.opportunities.distinct("league_level", query))))
    return {"countries": countries, "positions": positions, "leagues": leagues}

@api_router.get("/opportunities", response_model=List[Opportunity])
async def get_opportunities(
    current_user: dict = Depends(get_current_user),
    page: int = 1,
    limit: int = 5,
    country: Optional[str] = None,
    position: Optional[str] = None,
    league: Optional[str] = None,
):
    await auto_close_expired_opportunities(db)
    query = {"status": {"$in": ["published", "filled"]}}
    if country:
        query["$or"] = [{"country": country}, {"club_country": country}]
    if position:
        query["position"] = position
    if league:
        query["league_level"] = league
    skip = (page - 1) * limit
    opportunities = await db.opportunities.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    opportunities = await attach_applicant_counts(opportunities)

    # Anonymize opportunities for players
    if current_user["role"] == "player":
        opportunities = await anonymize_opportunities(opportunities, db)

    return [Opportunity(**opp) for opp in opportunities]

@api_router.get("/opportunities/recommended", response_model=List[Opportunity])
async def get_recommended_opportunities(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not player:
        return []
    
    query = {"status": "published"}
    if player.get("position"):
        query["position"] = player["position"]

    opportunities = await db.opportunities.find(query, {"_id": 0}).to_list(100)
    opportunities = await attach_applicant_counts(opportunities)
    opportunities = await anonymize_opportunities(opportunities, db)
    return [Opportunity(**opp) for opp in opportunities]

@api_router.post("/applications", response_model=Application)
async def create_application(app_create: ApplicationCreate, background_tasks: BackgroundTasks, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['player', 'academy']:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Academy must provide a player_id from their roster
    if current_user['role'] == 'academy':
        if not app_create.player_id:
            raise HTTPException(status_code=400, detail="Academy must specify a player_id")
        academy_player = await db.players.find_one({"user_id": app_create.player_id, "academy_id": current_user['user_id']}, {"_id": 0})
        if not academy_player:
            raise HTTPException(status_code=403, detail="Player does not belong to your academy")
        acting_player_id = app_create.player_id
    else:
        acting_player_id = current_user['user_id']
        # Block unapproved players who registered directly (not created by an academy)
        player_check = await db.players.find_one({"user_id": acting_player_id}, {"_id": 0, "approved": 1, "academy_id": 1})
        if not player_check or (not player_check.get("approved") and not player_check.get("academy_id")):
            raise HTTPException(status_code=403, detail="Your profile must be approved by our team before you can apply to opportunities")

    # Get opportunity and check status
    opp = await db.opportunities.find_one({"id": app_create.opportunity_id}, {"_id": 0})
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    if opp.get("status") != "published":
        raise HTTPException(status_code=400, detail="Opportunity is not published")
    
    # Check credits
    credit_cost = opp.get("credit_cost", 0) or 0
    if credit_cost > 0 and current_user['role'] == 'player':
        balance = await get_player_credits(current_user["user_id"])
        if balance < credit_cost:
            raise HTTPException(status_code=400, detail=f"Insufficient credits. Need {credit_cost}, have {balance}")
    elif credit_cost > 0 and current_user['role'] == 'academy':
        balance = await get_academy_credits(current_user["user_id"])
        if balance < credit_cost:
            raise HTTPException(status_code=400, detail=f"Insufficient credits. Need {credit_cost}, have {balance}")

    existing = await db.applications.find_one({
        "player_id": acting_player_id,
        "opportunity_id": app_create.opportunity_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Already applied")

    opportunity = await db.opportunities.find_one({"id": app_create.opportunity_id}, {"_id": 0})
    if not opportunity:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    # Check mandatory requirements
    requirements = opportunity.get("requirements", [])
    if requirements and current_user['role'] == 'player':
        player = await db.players.find_one({"user_id": acting_player_id}, {"_id": 0})
        missing_req = []
        if "highlight_video" in requirements and not player.get("highlight_video"):
            missing_req.append("Highlight Video")
        if "full_match" in requirements:
            match_archive = await db.match_archive.find_one({"player_id": acting_player_id})
            if not player.get("full_game_videos") and not match_archive:
                missing_req.append("Full Match Video")
        if "profile_picture" in requirements and not player.get("profile_picture"):
            missing_req.append("Profile Photo")
        if "cv" in requirements and not player.get("cv"):
            missing_req.append("CV / Resume")
        if missing_req:
            raise HTTPException(status_code=400, detail=f"Missing required info: {', '.join(missing_req)}")

    player = await db.players.find_one({"user_id": acting_player_id}, {"_id": 0})

    app_doc = {
        "id": str(uuid.uuid4()),
        "opportunity_id": app_create.opportunity_id,
        "player_id": acting_player_id,
        "submitted_by_academy": current_user['user_id'] if current_user['role'] == 'academy' else None,
        "player_name": player.get('name', 'Unknown'),
        "club_id": opportunity['club_id'],
        "status": "submitted",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.applications.insert_one(app_doc)

    # Deduct credits if opportunity has a credit cost
    credit_cost = opportunity.get("credit_cost", 0) or 0
    if credit_cost > 0 and current_user['role'] == 'player':
        player_credits = await get_player_credits(acting_player_id)
        if player_credits < credit_cost:
            await db.applications.delete_one({"id": app_doc["id"]})
            raise HTTPException(status_code=400, detail=f"Insufficient credits. Need {credit_cost}, have {player_credits}")
        await deduct_credits(
            acting_player_id,
            credit_cost,
            "application_spend",
            f"Application to {opportunity.get('position', 'opportunity')}",
            app_create.opportunity_id
        )
        await db.applications.update_one(
            {"id": app_doc["id"]},
            {"$set": {"credit_cost": credit_cost}}
        )
    elif credit_cost > 0 and current_user['role'] == 'academy':
        academy_credits = await get_academy_credits(current_user["user_id"])
        if academy_credits < credit_cost:
            await db.applications.delete_one({"id": app_doc["id"]})
            raise HTTPException(status_code=400, detail=f"Insufficient credits. Need {credit_cost}, have {academy_credits}")
        await deduct_academy_credits(
            current_user["user_id"],
            credit_cost,
            "application_spend",
            f"Application to {opportunity.get('position', 'opportunity')}",
            app_create.opportunity_id
        )
        await db.applications.update_one(
            {"id": app_doc["id"]},
            {"$set": {"credit_cost": credit_cost}}
        )
    
    # Email notification to the org
    try:
        org_email = await get_user_email(opportunity["club_id"])
        if org_email:
            background_tasks.add_task(
                send_new_application_received,
                org_email,
                opportunity.get("club_name", ""),
                player.get("name", "A player"),
                opportunity.get("position") or (opportunity.get("positions") or [""])[0],
                opportunity.get("league_level", "")
            )
    except Exception as e:
        logger.error(f"Failed to schedule application received email: {e}")

    # Auto-add player to the org's recruitment pipeline
    try:
        already_in_pipeline = await db.pipeline.find_one({
            "org_id": opportunity["club_id"],
            "player_id": acting_player_id
        })
        if not already_in_pipeline:
            await db.pipeline.insert_one({
                "id": str(uuid.uuid4()),
                "org_id": opportunity["club_id"],
                "player_id": acting_player_id,
                "stage": "New Application",
                "priority": "medium",
                "opportunity_id": app_create.opportunity_id,
                "scout_assigned": None,
                "internal_rating": None,
                "notes": [],
                "tags": [],
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat()
            })
    except Exception as e:
        logger.error(f"Failed to auto-add player to pipeline: {e}")

    return Application(**app_doc)

@api_router.get("/applications/my", response_model=List[dict])
async def get_my_applications(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    applications = await db.applications.find({"player_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    
    result = []
    for app in applications:
        opp = await db.opportunities.find_one({"id": app['opportunity_id']}, {"_id": 0})
        if opp:
            # Anonymize if needed
            if opp.get("visibility", "anonymous") != "public":
                opp["club_name"] = "Club"
                opp["club_id"] = "anonymous"
            entry = {**app, "opportunity": opp, "fit_score": app.get("fit_score", None)}
            # Attach rejection feedback if available
            if app.get("status") == "rejected":
                fb = await db.application_feedback.find_one({"application_id": app["id"]}, {"_id": 0})
                if fb:
                    entry["feedback"] = {
                        "reasons": fb.get("reasons", []),
                        "tips": fb.get("tips", []),
                        "message": fb.get("message"),
                        "other_text": fb.get("other_text"),
                    }
            result.append(entry)
    return result

# ============ CLUB ENDPOINTS ============
@api_router.get("/club/profile", response_model=ClubProfile)
async def get_club_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    club = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not club:
        raise HTTPException(status_code=404, detail="Profile not found")
    return ClubProfile(**club)

@api_router.put("/club/profile", response_model=ClubProfile)
async def update_club_profile(update: ClubUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.clubs.update_one({"user_id": current_user['user_id']}, {"$set": update_data})
    
    club = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return ClubProfile(**club)

@api_router.post("/opportunities", response_model=Opportunity)
async def create_opportunity(opp: OpportunityCreate, background_tasks: BackgroundTasks, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    # Look up org from correct collection based on role
    org_role = current_user['role']
    if org_role == 'federation':
        club = await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    elif org_role == 'agent':
        club = await db.agents.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    elif org_role == 'college':
        club = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        if not club:
            club = await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    elif org_role == 'specialist':
        club = await db.specialists.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    elif org_role == 'college_agency':
        club = await db.college_agencies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        COLLEGE_LEVELS = [
            "NCAA Division I", "NCAA Division II", "NCAA Division III",
            "NAIA", "NJCAA", "CCAA", "USports",
            "College / University", "College / University / NCAA Division I",
            "College / University / NCAA Division II",
        ]
        if opp.league_level and opp.league_level not in COLLEGE_LEVELS:
            raise HTTPException(status_code=400, detail="College agencies can only post college-level opportunities")
    else:
        club = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})

    opp_doc = {
        "id": str(uuid.uuid4()),
        "club_id": current_user['user_id'],
        "club_name": club.get('name', 'Unknown') if club else 'Unknown',
        "club_country": club.get('country') if club else None,
        **opp.model_dump(),
        "status": "pending_review",
        "admin_status": "pending_review",
        "credit_cost": None,
        "admin_notes": "",
        "public_feedback": "",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.opportunities.insert_one(opp_doc)

    # Auto-translate description in the background
    async def _translate_opp(opp_id: str, description: str):
        try:
            from ai_service import _get_client
            client = _get_client()
            async def _t(lang):
                r = await client.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=[
                        {"role": "system", "content": f"Translate the following soccer recruitment text to {lang}. Return ONLY the translation."},
                        {"role": "user", "content": description},
                    ],
                    max_tokens=800, temperature=0.2,
                )
                return r.choices[0].message.content.strip()
            desc_en, desc_fr = await asyncio.gather(_t("English"), _t("French"))
            await db.opportunities.update_one({"id": opp_id}, {"$set": {"description_en": desc_en, "description_fr": desc_fr}})
        except Exception as e:
            logger.error(f"Auto-translate opportunity {opp_id}: {e}")

    if opp.description:
        background_tasks.add_task(_translate_opp, opp_doc["id"], opp.description)

    # Email admin about new opportunity pending review
    try:
        admin_email = os.environ.get("ADMIN_EMAIL")
        if admin_email:
            org_name = opp_doc.get("club_name", "Unknown")
            position = opp.position or ((opp.positions or [""])[0] if opp.positions else "")
            background_tasks.add_task(
                send_admin_new_opportunity,
                admin_email,
                org_name,
                current_user["role"],
                position,
                opp.league_level or ""
            )
    except Exception as e:
        logger.error(f"Failed to schedule admin new opportunity email: {e}")

    return Opportunity(**opp_doc)

@api_router.get("/club/opportunities", response_model=List[Opportunity])
async def get_club_opportunities(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    await auto_close_expired_opportunities(db)
    opportunities = await db.opportunities.find({"club_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    opportunities = await attach_applicant_counts(opportunities)
    return [Opportunity(**opp) for opp in opportunities]

@api_router.put("/opportunities/{opportunity_id}/status")
async def update_opportunity_status(opportunity_id: str, status_update: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college", "analyst", "academy", "college_agency"]:
        raise HTTPException(status_code=403, detail="Not authorized")
    status = status_update.get("status")
    if status not in ["open", "closed", "filled"]:
        raise HTTPException(status_code=400, detail="Invalid status")
    await db.opportunities.update_one(
        {"id": opportunity_id, "club_id": current_user["user_id"]},
        {"$set": {"status": status}}
    )


@api_router.put("/opportunities/{opportunity_id}")
async def update_opportunity(opportunity_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college", "analyst", "academy", "college_agency"]:
        raise HTTPException(status_code=403, detail="Not authorized")
    opp = await db.opportunities.find_one({"id": opportunity_id, "club_id": current_user["user_id"]})
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    # Allow-list: organizations may only edit their own descriptive fields.
    # Moderation fields (status, admin_status, credit_cost, admin_notes,
    # public_feedback) are controlled exclusively by admin endpoints.
    EDITABLE_FIELDS = {
        "position", "positions", "country", "league_level", "salary_range",
        "contract_duration", "description", "age_min", "age_max", "deadline",
        "max_applicants", "requirements", "visibility",
    }
    safe_update = {k: v for k, v in update.items() if k in EDITABLE_FIELDS}
    safe_update["updated_at"] = datetime.now(timezone.utc).isoformat()
    safe_update["updated_by"] = current_user["user_id"]

    # Any edit to a published opportunity sends it back to pending review.
    # Admin must re-approve before it becomes visible to players again.
    if opp.get("status") == "published":
        safe_update["status"] = "pending_review"
        safe_update["admin_status"] = "pending_review"

    await db.opportunities.update_one({"id": opportunity_id}, {"$set": safe_update})
    # Log change for admin monitoring
    await db.opportunity_changes.insert_one({
        "id": str(__import__("uuid").uuid4()),
        "opportunity_id": opportunity_id,
        "club_id": current_user["user_id"],
        "changes": update,
        "changed_at": datetime.now(timezone.utc).isoformat()
    })
    return {"message": "Opportunity updated"}

@api_router.get("/admin/opportunity-changes")
async def get_opportunity_changes(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    changes = await db.opportunity_changes.find({}, {"_id": 0}).sort("changed_at", -1).to_list(200)
    return changes

@api_router.delete("/opportunities/{opportunity_id}")
async def delete_opportunity(opportunity_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    result = await db.opportunities.delete_one({"id": opportunity_id, "club_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {"message": "Deleted"}

@api_router.get("/club/applications", response_model=List[dict])
async def get_club_applications(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    applications = await db.applications.find({"club_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    
    result = []
    for app in applications:
        player = await db.players.find_one({"user_id": app['player_id']}, {"_id": 0})
        opp = await db.opportunities.find_one({"id": app['opportunity_id']}, {"_id": 0})
        if player and opp:
            opp["applicants_count"] = await db.applications.count_documents({"opportunity_id": opp["id"]})
            # Calculate the same match score shown to the player for this opportunity
            match_score = None
            try:
                scores_result = await get_player_match_scores(
                    db, player.get("transfermarkt_url"), [opp], player_profile=player
                )
                if scores_result:
                    match_score = scores_result[0].get("fit_score")
            except Exception:
                match_score = None
            
            # Strip private info from player data
            player = strip_player_private_info(player)
            result.append({
                **app,
                "player": player,
                "opportunity": opp,
                "match_score": match_score
            })
    return result

@api_router.put("/applications/{application_id}/status")
async def update_application_status(
    application_id: str,
    status_update: ApplicationStatusUpdate,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    player_label = APPLICATION_STATUS_LABELS.get(status_update.status, status_update.status)
    result = await db.applications.update_one(
        {"id": application_id, "club_id": current_user["user_id"]},
        {"$set": {
            "status": status_update.status,
            "player_status_label": player_label,
            "updated_at": datetime.now(timezone.utc).isoformat()
        },
        "$push": {
            "status_history": {
                "status": status_update.status,
                "label": player_label,
                "changed_at": datetime.now(timezone.utc).isoformat()
            }
        }}
    )
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Application not found")
    
    # Notify player of status change
    try:
        application = await db.applications.find_one({"id": application_id}, {"_id": 0})
        if application:
            status_messages = {
                "viewed": "Your application has been viewed",
                "shortlisted": "You have been shortlisted",
                "interview_requested": "An interview has been requested",
                "accepted": "Congratulations! Your application has been accepted",
                "rejected": "Your application status has been updated"
            }
            msg = status_messages.get(status_update.status, f"Your application status changed to {status_update.status}")
            # Get opportunity name for context
            opp = await db.opportunities.find_one({"id": application.get("opportunity_id")}, {"_id": 0, "position": 1, "league_level": 1})
            opp_label = f"{opp.get('position', '')} — {opp.get('league_level', '')}" if opp else "your application"
            await create_notification(
                application.get("player_id"),
                "application_update",
                f"📋 {msg} — {opp_label}",
                {"application_id": application_id, "status": status_update.status, "opportunity_label": opp_label, "opportunity_id": application.get("opportunity_id")}
            )
    except Exception as e:
        print(f"Notification error: {e}")
    

        if app:
            new_stage = STATUS_TO_PIPELINE_STAGE.get(status_update.status)
            AUTO_PIPELINE_STATUSES = ["interested"]
            
            if new_stage and status_update.status in AUTO_PIPELINE_STATUSES:
                existing = await db.pipeline.find_one({
                    "player_id": app["player_id"],
                    "org_id": current_user["user_id"]
                })
                
                if existing:
                    await db.pipeline.update_one(
                        {"id": existing["id"]},
                        {"$set": {"stage": new_stage, "opportunity_id": app.get("opportunity_id"), "updated_at": datetime.now(timezone.utc).isoformat()}}
                    )
                    print("DEBUG: Updated existing pipeline entry")
                else:
                    import uuid as uuid_mod
                    pp = {
                        "id": str(uuid_mod.uuid4()),
                        "org_id": current_user["user_id"],
                        "player_id": app["player_id"],
                        "opportunity_id": app.get("opportunity_id"),
                        "stage": new_stage,
                        "priority": "medium",
                        "scout_assigned": None,
                        "internal_rating": None,
                        "notes": [],
                        "tags": [],
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "updated_at": datetime.now(timezone.utc).isoformat()
                    }
                    await db.pipeline.insert_one(pp)
                    print("DEBUG: Created new pipeline entry!")
                    
                    await create_notification(
                        app["player_id"],
                        "pipeline_update",
                        "🎯 You have been added to a recruitment pipeline",
                        {"org_id": current_user["user_id"]}
                    )
    except Exception as e:
        import traceback
        print(f"Pipeline sync error: {e}")
        traceback.print_exc()
    
    # Send email notification to player
    try:
        app = await db.applications.find_one({"id": application_id}, {"_id": 0})
        if app:
            player = await db.players.find_one({"user_id": app["player_id"]}, {"_id": 0})
            if player and player.get("email"):
                await send_application_status_update(player["email"], player.get("name", "Player"), status_update.status)
    except Exception as e:
        print(f"Email error: {e}")
    return {"message": "Status updated"}


@api_router.post("/applications/{application_id}/reject-with-feedback")
async def reject_application_with_feedback(
    application_id: str,
    feedback: RejectionFeedbackCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Validate reasons
    if not feedback.reasons:
        raise HTTPException(status_code=400, detail="At least one reason is required")
    invalid_reasons = [r for r in feedback.reasons if r not in VALID_REJECTION_REASONS]
    if invalid_reasons:
        raise HTTPException(status_code=400, detail=f"Invalid reason codes: {invalid_reasons}")
    if "other" in feedback.reasons and not (feedback.other_text and feedback.other_text.strip()):
        raise HTTPException(status_code=400, detail="other_text is required when 'other' is selected")
    if feedback.other_text and len(feedback.other_text) > 200:
        raise HTTPException(status_code=400, detail="other_text must be 200 characters or fewer")
    if feedback.message and len(feedback.message) > 300:
        raise HTTPException(status_code=400, detail="message must be 300 characters or fewer")
    if feedback.tips:
        invalid_tips = [t for t in feedback.tips if t not in VALID_REJECTION_TIPS]
        if invalid_tips:
            raise HTTPException(status_code=400, detail=f"Invalid tip codes: {invalid_tips}")

    # Verify ownership
    application = await db.applications.find_one({"id": application_id, "club_id": current_user["user_id"]}, {"_id": 0})
    if not application:
        raise HTTPException(status_code=404, detail="Application not found")

    # Idempotency guard
    existing_feedback = await db.application_feedback.find_one({"application_id": application_id}, {"_id": 0})
    if existing_feedback:
        raise HTTPException(status_code=409, detail="Feedback already submitted for this application")

    # Save feedback
    feedback_doc = {
        "id": str(__import__("uuid").uuid4()),
        "application_id": application_id,
        "reasons": feedback.reasons,
        "tips": feedback.tips or [],
        "message": feedback.message,
        "other_text": feedback.other_text if "other" in feedback.reasons else None,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.application_feedback.insert_one(feedback_doc)

    # Update application status to rejected
    player_label = APPLICATION_STATUS_LABELS.get("rejected", "rejected")
    await db.applications.update_one(
        {"id": application_id},
        {"$set": {
            "status": "rejected",
            "player_status_label": player_label,
            "updated_at": datetime.now(timezone.utc).isoformat()
        },
        "$push": {
            "status_history": {
                "status": "rejected",
                "label": player_label,
                "changed_at": datetime.now(timezone.utc).isoformat()
            }
        }}
    )

    # In-app notification
    try:
        opp = await db.opportunities.find_one({"id": application.get("opportunity_id")}, {"_id": 0, "position": 1, "league_level": 1})
        opp_label = f"{opp.get('position', '')} — {opp.get('league_level', '')}" if opp else "your application"
        await create_notification(
            application.get("player_id"),
            "application_update",
            f"Your application has been updated — {opp_label}",
            {"application_id": application_id, "status": "rejected"}
        )
    except Exception as e:
        print(f"Notification error: {e}")

    # Send email with feedback in background
    try:
        player = await db.players.find_one({"user_id": application["player_id"]}, {"_id": 0})
        if player and player.get("email"):
            opp_for_email = await db.opportunities.find_one({"id": application.get("opportunity_id")}, {"_id": 0})
            opp_title = f"{opp_for_email.get('position', '')} — {opp_for_email.get('league_level', '')}" if opp_for_email else "your application"
            club = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
            org_name = club.get("name", "The organization") if club else "The organization"
            org_is_anonymous = (opp_for_email or {}).get("visibility", "anonymous") != "public"
            background_tasks.add_task(
                send_rejection_with_feedback,
                player["email"],
                player.get("name", "Player"),
                opp_title,
                org_name,
                org_is_anonymous,
                feedback.reasons,
                feedback.other_text if "other" in feedback.reasons else None,
                feedback.tips or [],
                feedback.message or "",
            )
    except Exception as e:
        print(f"Email error: {e}")

    return {"message": "Application rejected with feedback"}


@api_router.get("/players/{player_id}/verification")
async def get_player_verification_public(player_id: str, current_user: dict = Depends(get_current_user)):
    verification = await db.verifications.find_one({"user_id": player_id}, {"_id": 0, "admin_notes": 0})
    if not verification:
        player = await db.players.find_one({"user_id": player_id}, {"_id": 0}) or {}
        return {"user_id": player_id, "verified": player.get("verified", False), "badges": [], "quality_level": None, "quality_score": calculate_quality_score(player)}
    verification.pop("admin_notes", None)
    return verification

@api_router.get("/players/{player_id}", response_model=PlayerProfile)
async def get_player_detail(player_id: str, current_user: dict = Depends(get_current_user)):
    """Get detailed player profile by user_id"""
    if current_user['role'] not in ['club', 'admin', 'federation', 'college', 'agent', 'specialist', 'analyst', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")

    # Send profile viewed notification (not for academy viewing their own player)
    if current_user["role"] in ["club", "federation", "college", "agent", "college_agency"] and current_user["user_id"] != player_id:
        try:
            org = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.agents.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.college_agencies.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "country": 1})
            org_name = org.get("name", "An organization") if org else "An organization"
            org_level = org.get("playing_level") or org.get("league_level", "") if org else ""
            org_country = org.get("country", "") if org else ""
            role_label = "College Agency" if current_user["role"] == "college_agency" else ("College" if current_user["role"] == "college" else current_user["role"].capitalize())
            level_info = f" ({org_level}" + (f" · {org_country}" if org_country else "") + ")" if org_level else (f" ({org_country})" if org_country else "")
            await create_notification(
                player_id, "profile_viewed",
                f"A {role_label} viewed your profile{level_info}",
                {"viewer_id": current_user["user_id"], "viewer_role": current_user["role"]}
            )
        except Exception:
            pass

    player = await db.players.find_one({"user_id": player_id, "approved": True}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    # Strip private info for non-admin users
    if current_user['role'] != 'admin':
        player = strip_player_private_info(player)
    
    return PlayerProfile(**player)

@api_router.get("/players", response_model=List[PlayerProfile])
async def get_players(
    position: Optional[str] = None,
    nationality: Optional[str] = None,
    level: Optional[str] = None,
    name: Optional[str] = None,
    has_highlights: Optional[bool] = None,
    has_full_game: Optional[bool] = None,
    badge: Optional[str] = None,
    page: int = 1,
    limit: int = 20,
    quality_level: Optional[str] = None,
    representation_status: Optional[str] = None,
    mandate_status: Optional[str] = None,
    min_quality_score: Optional[int] = None,
    national_team: Optional[str] = None,
    residence_country: Optional[str] = None,
    nationality_2: Optional[str] = None,
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    gender: Optional[str] = None,
    min_height: Optional[int] = None,
    max_height: Optional[int] = None,
    preferred_foot: Optional[str] = None,
    looking_for: Optional[str] = None,
    contract_status: Optional[str] = None,
    secondary_position: Optional[str] = None,
    min_weight: Optional[int] = None,
    max_weight: Optional[int] = None,
    language: Optional[str] = None,
    no_agent: Optional[bool] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")

    query = {"approved": True, "account_status": {"$nin": ["suspended", "banned"]}}
    if position:
        query['position'] = position
    if nationality:
        query['nationality'] = nationality
    if level:
        query['playing_level'] = level
    if name:
        query['name'] = {"$regex": name, "$options": "i"}  # Case-insensitive search
    if has_highlights:
        query['highlight_video'] = {"$exists": True, "$not": {"$in": [None, "", "null", "undefined"]}}
    if has_full_game:
        archive_entries = await db.match_archive.distinct("player_id")
        query['user_id'] = {"$in": archive_entries}

    # Representation status filters
    if no_agent:
        query["representation_status"] = {"$nin": ["represented"]}
    elif representation_status:
        query["representation_status"] = representation_status
    if mandate_status:
        query["mandate_status"] = mandate_status

    # Visibility filter - only show active/verified players
    query["$or"] = [
        {"profile_status": {"$in": ["active", "verified"]}},
        {"profile_status": {"$exists": False}},  # Legacy players without status
        {"highlight_video": {"$exists": True, "$ne": ""}},  # Legacy check
    ]

    # National team filter
    if national_team:
        query["national_team"] = national_team
    if residence_country:
        query["residence_country"] = residence_country
    if nationality_2:
        query["nationality_2"] = nationality_2
    if min_age:
        query["age"] = query.get("age", {})
        query["age"]["$gte"] = min_age
    if max_age:
        query.setdefault("age", {})
        query["age"]["$lte"] = max_age
    if gender:
        query["gender"] = gender
    if min_height:
        query.setdefault("height", {})
        query["height"]["$gte"] = min_height
    if max_height:
        query.setdefault("height", {})
        query["height"]["$lte"] = max_height
    if preferred_foot:
        query["preferred_foot"] = preferred_foot
    if looking_for:
        query["looking_for"] = {"$in": [looking_for, "All"]}
    if contract_status:
        query["contract_status"] = contract_status
    if secondary_position:
        query["secondary_position"] = secondary_position
    if min_weight:
        query.setdefault("weight", {})
        query["weight"]["$gte"] = min_weight
    if max_weight:
        query.setdefault("weight", {})
        query["weight"]["$lte"] = max_weight
    if language:
        query["languages"] = language

    # Min quality score filter — filters directly on player profile completion_score
    if min_quality_score:
        query["completion_score"] = {"$gte": min_quality_score}

    # Badge and quality level filters - lookup from verifications collection
    if badge or quality_level:
        verif_query = {}
        if badge:
            verif_query["badges"] = badge
        if quality_level:
            verif_query["quality_level"] = quality_level
        verif_user_ids = await db.verifications.distinct("user_id", verif_query)
        if "user_id" in query and "$in" in query["user_id"]:
            query["user_id"]["$in"] = list(set(query["user_id"]["$in"]) & set(verif_user_ids))
        else:
            query["user_id"] = {"$in": verif_user_ids}

    # Fetch a larger pool to allow fair re-ranking with premium tiebreaker
    pool_size = max(limit * 3, 60)
    all_matching = await db.players.find(query, {"_id": 0}).limit(pool_size).to_list(pool_size)
    
    # Moderate featured visibility: small tiebreaker boost for Premium players.
    # This only reorders among players with similar profile quality - it does not
    # override filters or push less relevant players above more relevant ones.
    def ranking_key(p):
        base_score = p.get("completion_score", 0) or 0
        premium_boost = 3 if p.get("is_premium") else 0  # small, secondary factor
        return -(base_score + premium_boost)
    
    all_matching.sort(key=ranking_key)
    
    skip = (page - 1) * limit
    players = all_matching[skip:skip + limit]
    
    # Strip private info for club users
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]

@api_router.get("/players/recommended-list", response_model=List[PlayerProfile])
async def get_recommended_players(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    club = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    
    opportunities = await db.opportunities.find({"club_id": current_user['user_id']}, {"_id": 0}).to_list(100)
    
    if not opportunities:
        players = await db.players.find({"approved": True}, {"_id": 0}).to_list(20)
        # Strip private info
        players = [strip_player_private_info(p) for p in players]
        return [PlayerProfile(**p) for p in players]
    
    positions = list(set([opp['position'] for opp in opportunities]))
    query = {"approved": True, "position": {"$in": positions}}
    
    if club.get('country'):
        query['nationality'] = club['country']
    
    players = await db.players.find(query, {"_id": 0}).to_list(100)
    # Strip private info
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]

@api_router.post("/favorites", response_model=Favorite)
async def add_favorite(fav: FavoriteCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    existing = await db.favorites.find_one({
        "club_id": current_user['user_id'],
        "player_id": fav.player_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Already favorited")
    
    fav_doc = {
        "id": str(uuid.uuid4()),
        "club_id": current_user['user_id'],
        "player_id": fav.player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.favorites.insert_one(fav_doc)
    return Favorite(**fav_doc)

@api_router.get("/favorites", response_model=List[PlayerProfile])
async def get_favorites(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    favorites = await db.favorites.find({"club_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    player_ids = [fav['player_id'] for fav in favorites]
    
    players = await db.players.find({"user_id": {"$in": player_ids}}, {"_id": 0}).to_list(1000)
    # Strip private info
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]

@api_router.delete("/favorites/{player_id}")
async def remove_favorite(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'college', 'analyst', 'federation', 'agent', 'specialist', 'academy', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    result = await db.favorites.delete_one({"club_id": current_user['user_id'], "player_id": player_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return {"message": "Removed"}

# ============ ADMIN ENDPOINTS ============
@api_router.post("/admin/bulk-grant-credits")
async def bulk_grant_credits(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    players = await db.players.find({}, {"_id": 0, "user_id": 1}).to_list(length=None)
    count = 0
    for p in players:
        await add_credits(p["user_id"], 5, "bonus", "5 bonus credits granted to all players")
        count += 1
    return {"granted_to": count, "credits_each": 5}

@api_router.get("/admin/stats", response_model=AdminStats)
async def get_admin_stats(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    total_players = await db.players.count_documents({})
    total_clubs = await db.clubs.count_documents({})
    total_federations = await db.federations.count_documents({})
    total_agents = await db.agents.count_documents({})
    total_specialists = await db.specialists.count_documents({})
    total_applications = await db.applications.count_documents({})
    pending_players = await db.players.count_documents({"approved": False})
    pending_clubs = await db.clubs.count_documents({"approved": False})
    pending_federations = await db.federations.count_documents({"approved": False})
    pending_agents = await db.agents.count_documents({"approved": False})
    pending_specialists = await db.specialists.count_documents({"approved": False})
    
    return AdminStats(
        total_players=total_players,
        total_clubs=total_clubs,
        total_federations=total_federations,
        total_agents=total_agents,
        total_specialists=total_specialists,
        total_applications=total_applications,
        pending_approvals=pending_players + pending_clubs + pending_federations + pending_agents + pending_specialists
    )

@api_router.get("/admin/players", response_model=List[PlayerProfile])
async def get_all_players(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    players = await db.players.find({}, {"_id": 0}).to_list(1000)
    return [PlayerProfile(**p) for p in players]

@api_router.get("/admin/clubs", response_model=List[ClubProfile])
async def get_all_clubs(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    # Exclude college-role users so colleges only appear in /admin/colleges
    college_user_ids = await db.users.distinct("id", {"role": "college"})
    clubs = await db.clubs.find({"user_id": {"$nin": college_user_ids}}, {"_id": 0}).to_list(1000)
    return [ClubProfile(**c) for c in clubs]

@api_router.put("/admin/players/{user_id}/approve")
async def approve_player(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.players.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Player not found")
    # Notify matching organizations and federations when player is approved
    if approval.approved:
        player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
        if player:
            await notify_orgs_of_new_player(player)
            await notify_federations_of_player(player)
    return {"message": "Updated"}

@api_router.put("/admin/players/{user_id}/verify")
async def verify_player(user_id: str, verified: bool, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")

    result = await db.players.update_one({"user_id": user_id}, {"$set": {"verified": verified}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Player not found")
    return {"message": "Updated"}

VALID_PLAYER_REJECTION_REASONS = {
    "incomplete_profile", "missing_video", "invalid_video", "not_football",
    "fake_profile", "duplicate_account", "quality_too_low", "criteria_not_met",
    "age_underage", "spam_bot",
}

class PlayerRejection(BaseModel):
    reasons: List[str]
    message: Optional[str] = None

@api_router.post("/admin/players/{user_id}/reject")
async def reject_player_registration(
    user_id: str,
    body: PlayerRejection,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    if not body.reasons:
        raise HTTPException(status_code=422, detail="At least one reason is required")
    invalid = [r for r in body.reasons if r not in VALID_PLAYER_REJECTION_REASONS]
    if invalid:
        raise HTTPException(status_code=422, detail=f"Invalid reasons: {invalid}")
    if body.message and len(body.message) > 500:
        raise HTTPException(status_code=422, detail="Message must be 500 characters or less")

    player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    await db.players.update_one(
        {"user_id": user_id},
        {"$set": {
            "rejected": True,
            "approved": False,
            "rejection_reasons": body.reasons,
            "rejection_message": body.message,
            "rejected_at": datetime.now(timezone.utc).isoformat(),
        }}
    )

    player_email = player.get("email")
    if not player_email:
        user_doc = await db.users.find_one({"id": user_id}, {"_id": 0, "email": 1})
        player_email = user_doc.get("email") if user_doc else None

    if player_email:
        background_tasks.add_task(
            send_player_registration_rejection,
            player_email,
            player.get("name", "Player"),
            body.reasons,
            body.message,
        )

    return {"message": "Player rejected"}

@api_router.put("/admin/clubs/{user_id}/approve")
async def approve_club(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.clubs.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Club not found")
    return {"message": "Updated"}


@api_router.get("/admin/federations", response_model=List[FederationProfile])
async def get_all_federations(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    federations = await db.federations.find({}, {"_id": 0}).to_list(1000)
    return [FederationProfile(**f) for f in federations]


@api_router.put("/admin/federations/{user_id}/approve")
async def approve_federation(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.federations.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Federation not found")
    return {"message": "Updated"}


@api_router.put("/admin/federations/{user_id}/verify")
async def verify_federation(user_id: str, current_user: dict = Depends(get_current_user)):
    """Admin verifies a federation - gives them a verified badge"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.federations.update_one(
        {"user_id": user_id},
        {"$set": {"verified": True, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Federation not found")
    
    # Notify federation
    notification = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "type": "verification",
        "title": "Federation Verified!",
        "message": "Your federation has been verified. A verified badge will now appear on your profile.",
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.notifications.insert_one(notification)
    await sio.emit("account_approved", {
        "approved": True,
        "message": notification["message"]
    }, room=f"user_{user_id}")
    
    return {"message": "Federation verified successfully"}

@api_router.put("/admin/federations/{user_id}/unverify")
async def unverify_federation(user_id: str, current_user: dict = Depends(get_current_user)):
    """Admin removes verification from a federation"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.federations.update_one(
        {"user_id": user_id},
        {"$set": {"verified": False, "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Federation not found")
    return {"message": "Federation verification removed"}

@api_router.delete("/admin/users/{user_id}")
async def delete_user(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")

    await db.users.delete_one({"id": user_id})
    await db.players.delete_one({"user_id": user_id})
    await db.clubs.delete_one({"user_id": user_id})
    await db.federations.delete_one({"user_id": user_id})
    await db.agents.delete_one({"user_id": user_id})
    await db.specialists.delete_one({"user_id": user_id})
    await db.academies.delete_one({"user_id": user_id})
    await db.college_agencies.delete_one({"user_id": user_id})
    await db.players.delete_many({"academy_id": user_id})

    # Cascade cleanup of associated data across the platform
    await db.applications.delete_many({"$or": [{"player_id": user_id}, {"club_id": user_id}]})
    await db.credit_transactions.delete_many({"user_id": user_id})
    await db.favorites.delete_many({"$or": [{"player_id": user_id}, {"org_id": user_id}]})
    await db.notifications.delete_many({"user_id": user_id})
    await db.subscriptions.delete_many({"user_id": user_id})
    await db.reports.delete_many({"$or": [{"reporter_id": user_id}, {"reported_user_id": user_id}]})
    await db.chat_requests.delete_many({"$or": [{"player_id": user_id}, {"requester_id": user_id}]})
    await db.account_deletion_requests.delete_many({"user_id": user_id})

    return {"message": "User and all associated data deleted"}

@api_router.get("/admin/applications")
async def get_all_applications_admin(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    applications = await db.applications.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)
    
    # Enrich with player and opportunity names
    for app in applications:
        player = await db.players.find_one({"user_id": app.get("player_id")}, {"_id": 0, "name": 1})
        if player:
            app["player_name"] = player.get("name", "Unknown")
        opp = await db.opportunities.find_one({"id": app.get("opportunity_id")}, {"_id": 0, "position": 1, "club_name": 1, "country": 1})
        if opp:
            app["opportunity_title"] = f"{opp.get('position', '')} - {opp.get('club_name', '')} ({opp.get('country', '')})"
    
    return applications

@api_router.get("/admin/opportunities")
async def get_all_opportunities_admin(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403)
    opportunities = await db.opportunities.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    opportunities = await attach_applicant_counts(opportunities)

    # Fill in missing club_name from clubs/colleges/federations collections
    for opp in opportunities:
        if not opp.get("club_name") and opp.get("club_id"):
            org = await db.clubs.find_one({"user_id": opp["club_id"]}, {"_id": 0, "name": 1, "club_name": 1})
            if not org:
                org = await db.federations.find_one({"user_id": opp["club_id"]}, {"_id": 0, "name": 1})
            if not org:
                org = await db.agents.find_one({"user_id": opp["club_id"]}, {"_id": 0, "name": 1, "agency_name": 1})
            if org:
                opp["club_name"] = org.get("club_name") or org.get("agency_name") or org.get("name") or "Unknown"

    # Anonymize opportunities for players
    if current_user["role"] == "player":
        result = []
        for opp in opportunities:
            if opp.get("visibility", "anonymous") != "public":
                # Build anonymous label using club's playing level
                org_id = opp.get("club_id")
                club_profile = await db.clubs.find_one({"user_id": org_id}, {"_id": 0}) if org_id else None
                college_profile = await db.colleges.find_one({"user_id": org_id}, {"_id": 0}) if (org_id and not club_profile) else None
                country = opp.get("club_country", "")
                if college_profile:
                    anon_label = "Club"
                elif club_profile:
                    level = club_profile.get("playing_level", "") or club_profile.get("league_level", "")
                    level_map = {
                        "Professional": "Professional",
                        "Semi-Professional": "Semi-Professional",
                        "Amateur": "Amateur",
                        "University/College": "College",
                    }
                    clean_level = level_map.get(level, level)
                    level_label = f"{clean_level} Club" if clean_level else "Club"
                    anon_label = level_label
                else:
                    anon_label = "Club"
                opp["club_name"] = anon_label
                opp["club_id"] = "anonymous"
                opp.pop("club_logo", None)
                opp.pop("club_website", None)
                opp.pop("club_email", None)
                opp.pop("club_phone", None)
                opp.pop("club_city", None)
            result.append(opp)
        return [Opportunity(**opp) for opp in result]
    
    return [Opportunity(**opp) for opp in opportunities]

@api_router.put("/admin/opportunities/{opportunity_id}")
async def update_opportunity_admin(opportunity_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not an admin")
    allowed_fields = ["description", "position", "salary_range", "contract_duration", "deadline", "status", "league_level", "country"]
    update_data = {k: v for k, v in update.items() if k in allowed_fields}
    if update_data:
        await db.opportunities.update_one({"id": opportunity_id}, {"$set": update_data})
    return {"message": "Updated"}

@api_router.delete("/admin/opportunities/{opportunity_id}")
async def delete_opportunity_admin(opportunity_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.opportunities.delete_one({"id": opportunity_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {"message": "Deleted"}


# ============ COLLEGE ENDPOINTS ============
@api_router.get("/college/profile", response_model=CollegeProfile)
async def get_college_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'college':
        raise HTTPException(status_code=403, detail="Not a college")
    college = await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not college:
        college = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not college:
        raise HTTPException(status_code=404, detail="Profile not found")
    return CollegeProfile(**college)

@api_router.put("/college/profile", response_model=CollegeProfile)
async def update_college_profile(update: CollegeUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'college':
        raise HTTPException(status_code=403, detail="Not a college")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None and v != ""}

    existing_in_colleges = await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    target_collection = db.colleges if existing_in_colleges else db.clubs
    existing = existing_in_colleges or await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    
    if update_data:
        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        await target_collection.update_one(
            {"user_id": current_user['user_id']},
            {"$set": update_data},
            upsert=not existing
        )
    
    college = await target_collection.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not college:
        raise HTTPException(status_code=404, detail="Profile not found")
    return CollegeProfile(**college)

@api_router.get("/college/players", response_model=List[PlayerProfile])
async def get_college_players(
    position: Optional[str] = None,
    nationality: Optional[str] = None,
    level: Optional[str] = None,
    name: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'college':
        raise HTTPException(status_code=403, detail="Not a college")
    query = {"approved": True, "visibility": {"$in": ["public", "clubs_only", None]}}
    if position:
        query["position"] = position
    if nationality:
        query["nationality"] = nationality
    if level:
        query["playing_level"] = level
    if name:
        query["name"] = {"$regex": name, "$options": "i"}
    skip = (page - 1) * limit
    players = await db.players.find(query, {"_id": 0}).skip(skip).limit(limit).to_list(limit)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]

# ============ COLLEGE AGENCY ENDPOINTS ============
@api_router.get("/college-agency/profile", response_model=CollegeAgencyProfile)
async def get_college_agency_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'college_agency':
        raise HTTPException(status_code=403, detail="Not a college agency")
    agency = await db.college_agencies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not agency:
        raise HTTPException(status_code=404, detail="Profile not found")
    return CollegeAgencyProfile(**agency)

@api_router.put("/college-agency/profile", response_model=CollegeAgencyProfile)
async def update_college_agency_profile(update: CollegeAgencyUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'college_agency':
        raise HTTPException(status_code=403, detail="Not a college agency")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.college_agencies.update_one({"user_id": current_user['user_id']}, {"$set": update_data})
    agency = await db.college_agencies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return CollegeAgencyProfile(**agency)

# ============ FEDERATION ENDPOINTS ============
@api_router.get("/federation/profile", response_model=FederationProfile)
async def get_federation_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    federation = await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not federation:
        raise HTTPException(status_code=404, detail="Profile not found")
    return FederationProfile(**federation)


@api_router.put("/federation/profile", response_model=FederationProfile)
async def update_federation_profile(update: FederationUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.federations.update_one(
            {"user_id": current_user['user_id']},
            {"$set": update_data}
        )
    
    federation = await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return FederationProfile(**federation)


@api_router.get("/federation/players", response_model=List[PlayerProfile])
async def get_federation_players(
    position: Optional[str] = None,
    nationality: Optional[str] = None,
    level: Optional[str] = None,
    name: Optional[str] = None,
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    gender: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """Federation searches for players with filters"""
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    query = {"approved": True}
    if position:
        query['position'] = position
    if nationality:
        # Search across all nationality fields
        query['$or'] = [
            {'nationality': nationality},
            {'nationality_1': nationality},
            {'nationality_2': nationality},
            {'nationality_3': nationality}
        ]
    if level:
        query['playing_level'] = level
    if name:
        query['name'] = {"$regex": name, "$options": "i"}
    if min_age:
        query['age'] = {"$gte": min_age}
    if max_age:
        if 'age' in query:
            query['age']['$lte'] = max_age
        else:
            query['age'] = {"$lte": max_age}
    
    skip = (page - 1) * limit
    players = await db.players.find(query, {"_id": 0}).skip(skip).limit(limit).to_list(limit)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.get("/federation/recommended-players", response_model=List[PlayerProfile])
async def get_recommended_players_for_federation(current_user: dict = Depends(get_current_user), page: int = 1, limit: int = 20):
    """Get players recommended for this federation based on nationality match"""
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    federation = await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not federation or not federation.get('country'):
        return []
    
    country = federation['country']
    
    # Find players with matching nationality
    query = {
        "approved": True,
        "$or": [
            {'nationality': country},
            {'nationality_1': country},
            {'nationality_2': country},
            {'nationality_3': country}
        ]
    }
    
    skip = (page - 1) * limit
    players = await db.players.find(query, {"_id": 0}).skip(skip).limit(limit).to_list(limit)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


# ============ ACADEMY ENDPOINTS ============

@api_router.get("/academy/profile", response_model=AcademyProfile)
async def get_academy_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    academy = await db.academies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not academy:
        raise HTTPException(status_code=404, detail="Profile not found")
    return AcademyProfile(**academy)


@api_router.put("/academy/profile", response_model=AcademyProfile)
async def update_academy_profile(update: AcademyUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.academies.update_one({"user_id": current_user['user_id']}, {"$set": update_data})
    academy = await db.academies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return AcademyProfile(**academy)


@api_router.post("/academy/players")
async def create_academy_player(data: AcademyPlayerCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    player_id = str(uuid.uuid4())
    player_doc = {
        "user_id": player_id,
        "academy_id": current_user['user_id'],
        "approved": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **{k: v for k, v in data.model_dump().items() if v is not None}
    }
    await db.players.insert_one(player_doc)
    player_doc.pop("_id", None)
    return player_doc


@api_router.get("/academy/players")
async def get_academy_players(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    players = await db.players.find({"academy_id": current_user['user_id']}, {"_id": 0}).to_list(500)
    return players


@api_router.put("/academy/players/{player_id}")
async def update_academy_player(player_id: str, data: AcademyPlayerCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    player = await db.players.find_one({"user_id": player_id, "academy_id": current_user['user_id']}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    update_data = {k: v for k, v in data.model_dump().items() if v is not None}
    await db.players.update_one({"user_id": player_id}, {"$set": update_data})
    updated = await db.players.find_one({"user_id": player_id}, {"_id": 0})
    return updated


@api_router.delete("/academy/players/{player_id}")
async def delete_academy_player(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    result = await db.players.delete_one({"user_id": player_id, "academy_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Player not found")
    return {"message": "Player deleted"}


@api_router.get("/academy/applications")
async def get_academy_applications(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    # Get all player IDs for this academy
    academy_players = await db.players.find({"academy_id": current_user['user_id']}, {"_id": 0, "user_id": 1}).to_list(500)
    player_ids = [p["user_id"] for p in academy_players]
    applications = await db.applications.find(
        {"player_id": {"$in": player_ids}},
        {"_id": 0}
    ).sort("created_at", -1).to_list(500)
    # Enrich with player name and opportunity info
    for app in applications:
        player = await db.players.find_one({"user_id": app.get("player_id")}, {"_id": 0, "name": 1})
        if player:
            app["player_name"] = player.get("name")
        opp = await db.opportunities.find_one(
            {"id": app.get("opportunity_id")},
            {"_id": 0, "position": 1, "positions": 1, "country": 1, "club_name": 1, "club_country": 1, "league_level": 1, "salary_range": 1, "contract_duration": 1}
        )
        if opp:
            pos = opp.get("position") or (", ".join(opp["positions"]) if opp.get("positions") else "")
            app["position"] = pos
            app["club_name"] = opp.get("club_name")
            app["club_country"] = opp.get("club_country") or opp.get("country")
            app["league_level"] = opp.get("league_level")
            app["salary_range"] = opp.get("salary_range")
            app["contract_duration"] = opp.get("contract_duration")
            app["opportunity_title"] = f"{pos} — {opp.get('league_level', '')}" if pos else opp.get("league_level", "Opportunity")
    return applications


@api_router.get("/academy/credits")
async def get_academy_credits_endpoint(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    user_id = current_user['user_id']
    balance = await get_academy_credits(user_id)
    transactions = await db.credit_transactions.find(
        {"user_id": user_id, "user_type": "academy"}, {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    return {"balance": balance, "transactions": transactions}


@api_router.get("/admin/academy-credits/{user_id}")
async def admin_get_academy_credits(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403)
    balance = await get_academy_credits(user_id)
    transactions = await db.credit_transactions.find(
        {"user_id": user_id, "user_type": "academy"}, {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    return {"balance": balance, "transactions": transactions}


@api_router.get("/academy/chat-requests", response_model=List[dict])
async def get_academy_chat_requests(current_user: dict = Depends(get_current_user)):
    """Get all chat requests targeting any player in this academy"""
    if current_user['role'] != 'academy':
        raise HTTPException(status_code=403, detail="Not an academy")
    academy_players = await db.players.find(
        {"academy_id": current_user['user_id']}, {"_id": 0, "user_id": 1, "name": 1}
    ).to_list(1000)
    if not academy_players:
        return []
    player_ids = [p["user_id"] for p in academy_players]
    player_names = {p["user_id"]: p.get("name", "Unknown") for p in academy_players}
    requests = await db.chat_requests.find(
        {"player_id": {"$in": player_ids}}, {"_id": 0}
    ).sort("created_at", -1).to_list(500)
    for req in requests:
        req["player_display_name"] = player_names.get(req.get("player_id"), "Unknown Player")
    return requests


# Admin academy management
@api_router.get("/admin/academies")
async def get_all_academies(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    academies = await db.academies.find({}, {"_id": 0}).to_list(1000)
    return [AcademyProfile(**a) for a in academies]


@api_router.put("/admin/academies/{user_id}/approve")
async def approve_academy(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    result = await db.academies.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved, "status": "active" if approval.approved else "pending"}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Academy not found")
    if approval.approved:
        await sio.emit("account_approved", {"approved": True, "message": "Your academy has been approved!"}, room=f"user_{user_id}")
    return {"message": "Updated"}


@api_router.put("/admin/academies/{user_id}/verify")
async def verify_academy(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    await db.academies.update_one({"user_id": user_id}, {"$set": {"verified": True}})
    return {"message": "Academy verified"}


@api_router.put("/admin/academies/{user_id}/unverify")
async def unverify_academy(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    await db.academies.update_one({"user_id": user_id}, {"$set": {"verified": False}})
    return {"message": "Academy verification removed"}


# ============ COLLEGE AGENCY ADMIN ENDPOINTS ============
@api_router.get("/admin/college-agencies")
async def get_all_college_agencies(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    agencies = await db.college_agencies.find({}, {"_id": 0}).to_list(1000)
    return agencies

@api_router.put("/admin/college-agencies/{user_id}/approve")
async def approve_college_agency(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    new_status = "active" if approval.approved else "pending"
    result = await db.college_agencies.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved, "status": new_status}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="College agency not found")
    if approval.approved:
        user_doc = await db.users.find_one({"id": user_id}, {"_id": 0, "email": 1})
        agency = await db.college_agencies.find_one({"user_id": user_id}, {"_id": 0, "name": 1})
        if user_doc and agency:
            try:
                await send_org_approved(user_doc["email"], agency.get("name", ""), "college agency")
            except Exception:
                pass
        await sio.emit("account_approved", {"approved": True, "message": "Your college agency account has been approved!"}, room=f"user_{user_id}")
    return {"message": "Updated"}

@api_router.put("/admin/college-agencies/{user_id}")
async def update_college_agency_admin(user_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403)
    update.pop("_id", None)
    await db.college_agencies.update_one({"user_id": user_id}, {"$set": update})
    if update.get("approved") and update.get("status") == "approved":
        try:
            agency = await db.college_agencies.find_one({"user_id": user_id}, {"_id": 0})
            if agency:
                email = agency.get("rep_email") or agency.get("email")
                name = agency.get("name", "")
                await send_org_approved(email, name, "college agency")
        except Exception as e:
            print(f"Email error: {e}")
    return {"message": "Updated"}

@api_router.put("/admin/college-agencies/{user_id}/subscription")
async def update_college_agency_subscription(user_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403)
    update.pop("_id", None)
    await db.college_agencies.update_one({"user_id": user_id}, {"$set": update})
    return {"message": "Updated"}


# Federation favorites (scouting list)
@api_router.post("/federation/favorites")
async def add_federation_favorite(fav: FavoriteCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    existing = await db.federation_favorites.find_one({
        "federation_id": current_user['user_id'],
        "player_id": fav.player_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Already in scouting list")
    
    fav_doc = {
        "id": str(uuid.uuid4()),
        "federation_id": current_user['user_id'],
        "player_id": fav.player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.federation_favorites.insert_one(fav_doc)
    return {"message": "Added to scouting list"}


@api_router.get("/federation/favorites", response_model=List[PlayerProfile])
async def get_federation_favorites(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    favorites = await db.federation_favorites.find({"federation_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    player_ids = [fav['player_id'] for fav in favorites]
    
    players = await db.players.find({"user_id": {"$in": player_ids}}, {"_id": 0}).to_list(1000)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.delete("/federation/favorites/{player_id}")
async def remove_federation_favorite(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    result = await db.federation_favorites.delete_one({"federation_id": current_user['user_id'], "player_id": player_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not in scouting list")
    return {"message": "Removed from scouting list"}


# Federation Teams (U15, U17, U20, U23, Senior)
@api_router.get("/federation/teams")
async def get_federation_teams(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    teams = await db.federation_teams.find({"federation_id": current_user['user_id']}, {"_id": 0}).to_list(100)
    return teams


@api_router.post("/federation/teams")
async def create_federation_team(team: FederationTeamCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    team_doc = {
        "id": str(uuid.uuid4()),
        "federation_id": current_user['user_id'],
        "name": team.name,
        "description": team.description,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.federation_teams.insert_one(team_doc)
    # Remove MongoDB _id before returning
    team_doc.pop('_id', None)
    return team_doc


@api_router.delete("/federation/teams/{team_id}")
async def delete_federation_team(team_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    result = await db.federation_teams.delete_one({"id": team_id, "federation_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Team not found")
    
    # Also remove all players from this team
    await db.federation_team_players.delete_many({"team_id": team_id})
    return {"message": "Team deleted"}


@api_router.get("/federation/teams/{team_id}/players")
async def get_federation_team_players(team_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    team = await db.federation_teams.find_one({"id": team_id, "federation_id": current_user['user_id']}, {"_id": 0})
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    
    team_players = await db.federation_team_players.find({"team_id": team_id}, {"_id": 0}).to_list(1000)
    player_ids = [tp['player_id'] for tp in team_players]
    
    players = await db.players.find({"user_id": {"$in": player_ids}}, {"_id": 0}).to_list(1000)
    players = [strip_player_private_info(p) for p in players]
    
    # Add team-specific data
    result = []
    for p in players:
        team_player = next((tp for tp in team_players if tp['player_id'] == p['user_id']), None)
        result.append({
            **p,
            "added_at": team_player.get('added_at') if team_player else None,
            "notes": team_player.get('notes') if team_player else None
        })
    
    return result


@api_router.post("/federation/teams/{team_id}/players")
async def add_player_to_federation_team(
    team_id: str,
    player_data: FederationTeamPlayerAdd,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    team = await db.federation_teams.find_one({"id": team_id, "federation_id": current_user['user_id']}, {"_id": 0})
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    
    player = await db.players.find_one({"user_id": player_data.player_id}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    # Check if already in team
    existing = await db.federation_team_players.find_one({
        "team_id": team_id,
        "player_id": player_data.player_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Player already in this team")
    
    team_player_doc = {
        "id": str(uuid.uuid4()),
        "team_id": team_id,
        "federation_id": current_user['user_id'],
        "player_id": player_data.player_id,
        "player_name": player.get('name', 'Unknown'),
        "added_at": datetime.now(timezone.utc).isoformat(),
        "notes": player_data.notes
    }
    await db.federation_team_players.insert_one(team_player_doc)
    return {"message": "Player added to team"}


@api_router.delete("/federation/teams/{team_id}/players/{player_id}")
async def remove_player_from_federation_team(
    team_id: str,
    player_id: str,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'federation':
        raise HTTPException(status_code=403, detail="Not a federation")
    
    result = await db.federation_team_players.delete_one({
        "team_id": team_id,
        "federation_id": current_user['user_id'],
        "player_id": player_id
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Player not in team")
    return {"message": "Player removed from team"}


# ============ AGENT ENDPOINTS ============
@api_router.get("/agent/profile", response_model=AgentProfile)
async def get_agent_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    agent = await db.agents.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not agent:
        raise HTTPException(status_code=404, detail="Profile not found")
    return AgentProfile(**agent)


@api_router.put("/agent/profile", response_model=AgentProfile)
async def update_agent_profile(update: AgentUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.agents.update_one(
            {"user_id": current_user['user_id']},
            {"$set": update_data}
        )
    
    agent = await db.agents.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return AgentProfile(**agent)


@api_router.get("/agent/players", response_model=List[PlayerProfile])
async def get_agent_players(
    position: Optional[str] = None,
    nationality: Optional[str] = None,
    level: Optional[str] = None,
    name: Optional[str] = None,
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    page: int = 1,
    limit: int = 20,
    current_user: dict = Depends(get_current_user)
):
    """Agent searches for players with filters"""
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    query = {"approved": True}
    if position:
        query['position'] = position
    if nationality:
        query['$or'] = [
            {'nationality': nationality},
            {'nationality_1': nationality},
            {'nationality_2': nationality},
            {'nationality_3': nationality}
        ]
    if level:
        query['playing_level'] = level
    if name:
        query['name'] = {"$regex": name, "$options": "i"}
    if min_age:
        query['age'] = {"$gte": min_age}
    if max_age:
        if 'age' in query:
            query['age']['$lte'] = max_age
        else:
            query['age'] = {"$lte": max_age}
    
    skip = (page - 1) * limit
    players = await db.players.find(query, {"_id": 0}).skip(skip).limit(limit).to_list(limit)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.get("/agent/player/{player_id}", response_model=PlayerProfile)
async def get_agent_player_detail(player_id: str, current_user: dict = Depends(get_current_user)):
    """Agent views a specific player's profile"""
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    player = await db.players.find_one({"user_id": player_id, "approved": True}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    player = strip_player_private_info(player)
    return PlayerProfile(**player)


# Agent favorites (watchlist)
@api_router.post("/agent/favorites")
async def add_agent_favorite(fav: FavoriteCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    existing = await db.agent_favorites.find_one({
        "agent_id": current_user['user_id'],
        "player_id": fav.player_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Already in watchlist")
    
    fav_doc = {
        "id": str(uuid.uuid4()),
        "agent_id": current_user['user_id'],
        "player_id": fav.player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.agent_favorites.insert_one(fav_doc)
    return {"message": "Added to watchlist"}


@api_router.get("/agent/favorites", response_model=List[PlayerProfile])
async def get_agent_favorites(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    favorites = await db.agent_favorites.find({"agent_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    player_ids = [fav['player_id'] for fav in favorites]
    
    players = await db.players.find({"user_id": {"$in": player_ids}}, {"_id": 0}).to_list(1000)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.delete("/agent/favorites/{player_id}")
async def remove_agent_favorite(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    result = await db.agent_favorites.delete_one({
        "agent_id": current_user['user_id'],
        "player_id": player_id
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return {"message": "Removed from watchlist"}


@api_router.get("/agent/opportunities", response_model=List[Opportunity])
async def get_agent_opportunities(current_user: dict = Depends(get_current_user)):
    """Agent views all opportunities to match with players"""
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Not an agent")
    
    opportunities = await db.opportunities.find({"status": "published"}, {"_id": 0}).to_list(1000)
    
    # Anonymize opportunities for players
    if current_user["role"] == "player":
        result = []
        for opp in opportunities:
            if opp.get("visibility", "anonymous") != "public":
                # Build anonymous label using club's playing level
                org_id = opp.get("club_id")
                club_profile = await db.clubs.find_one({"user_id": org_id}, {"_id": 0}) if org_id else None
                college_profile = await db.colleges.find_one({"user_id": org_id}, {"_id": 0}) if (org_id and not club_profile) else None
                country = opp.get("club_country", "")
                if college_profile:
                    anon_label = "Club"
                elif club_profile:
                    level = club_profile.get("playing_level", "") or club_profile.get("league_level", "")
                    level_map = {
                        "Professional": "Professional",
                        "Semi-Professional": "Semi-Professional",
                        "Amateur": "Amateur",
                        "University/College": "College",
                    }
                    clean_level = level_map.get(level, level)
                    level_label = f"{clean_level} Club" if clean_level else "Club"
                    anon_label = level_label
                else:
                    anon_label = "Club"
                opp["club_name"] = anon_label
                opp["club_id"] = "anonymous"
                opp.pop("club_logo", None)
                opp.pop("club_website", None)
                opp.pop("club_email", None)
                opp.pop("club_phone", None)
                opp.pop("club_city", None)
            result.append(opp)
        return [Opportunity(**opp) for opp in result]
    
    return [Opportunity(**opp) for opp in opportunities]


# Admin Agent endpoints
@api_router.get("/admin/agents", response_model=List[AgentProfile])
async def get_all_agents(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    agents = await db.agents.find({}, {"_id": 0}).to_list(1000)
    return [AgentProfile(**a) for a in agents]


@api_router.put("/admin/agents/{user_id}/approve")
async def approve_agent(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    # First check if agent exists
    agent = await db.agents.find_one({"user_id": user_id}, {"_id": 0})
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    
    await db.agents.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    return {"message": "Updated"}


@api_router.put("/admin/agents/{user_id}/verify")
async def verify_agent(user_id: str, verified: bool, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")

    result = await db.agents.update_one({"user_id": user_id}, {"$set": {"verified": verified}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Agent not found")
    return {"message": "Updated"}


class LicenseVerification(BaseModel):
    license_type: str  # "FIFA", "FFF", "FA", "UEFA", "Other"

@api_router.put("/admin/agents/{user_id}/verify-license")
async def verify_agent_license(user_id: str, data: LicenseVerification, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    result = await db.agents.update_one(
        {"user_id": user_id},
        {"$set": {"license_verified": True, "license_type": data.license_type}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Agent not found")
    return {"message": "License verified"}


@api_router.put("/admin/agents/{user_id}/unverify-license")
async def unverify_agent_license(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    await db.agents.update_one({"user_id": user_id}, {"$set": {"license_verified": False}})
    return {"message": "License verification removed"}


# ============ SPECIALIST ENDPOINTS ============
@api_router.get("/specialist/profile", response_model=SpecialistProfile)
async def get_specialist_profile(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    specialist = await db.specialists.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not specialist:
        raise HTTPException(status_code=404, detail="Profile not found")
    if isinstance(specialist.get("certifications"), list):
        specialist["certifications"] = ", ".join(specialist["certifications"]) if specialist["certifications"] else None
    return SpecialistProfile(**specialist)


@api_router.put("/specialist/profile", response_model=SpecialistProfile)
async def update_specialist_profile(update: SpecialistUpdate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.specialists.update_one(
            {"user_id": current_user['user_id']},
            {"$set": update_data}
        )
    
    specialist = await db.specialists.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    return SpecialistProfile(**specialist)


@api_router.get("/specialist/players", response_model=List[PlayerProfile])
async def get_specialist_players(
    position: Optional[str] = None,
    nationality: Optional[str] = None,
    level: Optional[str] = None,
    name: Optional[str] = None,
    page: int = 1,
    limit: int = 20,
    current_user: dict = Depends(get_current_user)
):
    """Specialist searches for players to offer services"""
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    query = {"approved": True}
    if position:
        query['position'] = position
    if nationality:
        query['$or'] = [
            {'nationality': nationality},
            {'nationality_1': nationality},
            {'nationality_2': nationality},
            {'nationality_3': nationality}
        ]
    if level:
        query['playing_level'] = level
    if name:
        query['name'] = {"$regex": name, "$options": "i"}
    
    skip = (page - 1) * limit
    players = await db.players.find(query, {"_id": 0}).skip(skip).limit(limit).to_list(limit)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.get("/specialist/player/{player_id}", response_model=PlayerProfile)
async def get_specialist_player_detail(player_id: str, current_user: dict = Depends(get_current_user)):
    """Specialist views a specific player's profile"""
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    player = await db.players.find_one({"user_id": player_id, "approved": True}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    player = strip_player_private_info(player)
    return PlayerProfile(**player)


# Specialist favorites (client list)
@api_router.post("/specialist/favorites")
async def add_specialist_favorite(fav: FavoriteCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    existing = await db.specialist_favorites.find_one({
        "specialist_id": current_user['user_id'],
        "player_id": fav.player_id
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="Already in client list")
    
    fav_doc = {
        "id": str(uuid.uuid4()),
        "specialist_id": current_user['user_id'],
        "player_id": fav.player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.specialist_favorites.insert_one(fav_doc)
    return {"message": "Added to client list"}


@api_router.get("/specialist/favorites", response_model=List[PlayerProfile])
async def get_specialist_favorites(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    favorites = await db.specialist_favorites.find({"specialist_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    player_ids = [fav['player_id'] for fav in favorites]
    
    players = await db.players.find({"user_id": {"$in": player_ids}}, {"_id": 0}).to_list(1000)
    players = [strip_player_private_info(p) for p in players]
    return [PlayerProfile(**p) for p in players]


@api_router.delete("/specialist/favorites/{player_id}")
async def remove_specialist_favorite(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'specialist':
        raise HTTPException(status_code=403, detail="Not a specialist")
    
    result = await db.specialist_favorites.delete_one({
        "specialist_id": current_user['user_id'],
        "player_id": player_id
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return {"message": "Removed from client list"}


# Get specialist types and certifications
@api_router.get("/specialist/types")
async def get_specialist_types():
    """Get available specialist types and certifications"""
    return {
        "types": SPECIALIST_TYPES,
        "certifications": SPECIALIST_CERTIFICATIONS
    }


# Admin Specialist endpoints
@api_router.get("/admin/specialists", response_model=List[SpecialistProfile])
async def get_all_specialists(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    specialists = await db.specialists.find({}, {"_id": 0}).to_list(1000)
    result = []
    for s in specialists:
        if isinstance(s.get("certifications"), list):
            s["certifications"] = ", ".join(s["certifications"]) if s["certifications"] else None
        result.append(SpecialistProfile(**s))
    return result


@api_router.put("/admin/specialists/{user_id}/approve")
async def approve_specialist(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    # First check if specialist exists
    specialist = await db.specialists.find_one({"user_id": user_id}, {"_id": 0})
    if not specialist:
        raise HTTPException(status_code=404, detail="Specialist not found")
    
    await db.specialists.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    return {"message": "Updated"}


@api_router.put("/admin/specialists/{user_id}/verify")
async def verify_specialist(user_id: str, verified: bool, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    result = await db.specialists.update_one({"user_id": user_id}, {"$set": {"verified": verified}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="Specialist not found")
    return {"message": "Updated"}


# ============ MATCH ARCHIVE ENDPOINTS ============
@api_router.get("/player/match-archive")
async def get_player_match_archive(current_user: dict = Depends(get_current_user)):
    """Player gets their match archive"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    matches = await db.match_archive.find({"player_id": current_user['user_id']}, {"_id": 0}).sort("match_date", -1).to_list(100)
    return matches


@api_router.post("/player/match-archive")
async def add_match_to_archive(match: MatchArchiveCreate, current_user: dict = Depends(get_current_user)):
    """Player adds a match to their archive"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    match_doc = {
        "id": str(uuid.uuid4()),
        "player_id": current_user['user_id'],
        "video_link": match.video_link,
        "match_date": match.match_date,
        "opponent": match.opponent,
        "competition_level": match.competition_level,
        "description": match.description,
        "position_played": match.position_played,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.match_archive.insert_one(match_doc)
    match_doc.pop('_id', None)
    return match_doc


@api_router.delete("/player/match-archive/{match_id}")
async def delete_match_from_archive(match_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    result = await db.match_archive.delete_one({"id": match_id, "player_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Match not found")
    return {"message": "Match deleted"}


@api_router.get("/players/{player_id}/match-archive")
async def get_player_match_archive_public(player_id: str, current_user: dict = Depends(get_current_user)):
    """Clubs and federations can view player match archive"""
    if current_user['role'] not in ['club', 'federation', 'admin', 'college', 'agent', 'specialist', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    matches = await db.match_archive.find({"player_id": player_id}, {"_id": 0}).sort("match_date", -1).to_list(100)
    return matches


# ============ MATCH CALENDAR ENDPOINTS ============
@api_router.get("/player/match-calendar")
async def get_player_match_calendar(current_user: dict = Depends(get_current_user)):
    """Player gets their upcoming match calendar"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    matches = await db.match_calendar.find({"player_id": current_user['user_id']}, {"_id": 0}).sort("match_date", 1).to_list(100)
    return matches


@api_router.post("/player/match-calendar")
async def add_match_to_calendar(match: MatchCalendarCreate, current_user: dict = Depends(get_current_user)):
    """Player adds an upcoming match to their calendar"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    match_doc = {
        "id": str(uuid.uuid4()),
        "player_id": current_user['user_id'],
        "match_date": match.match_date,
        "match_time": match.match_time,
        "location": match.location,
        "stadium": match.stadium,
        "opponent": match.opponent,
        "competition": match.competition,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.match_calendar.insert_one(match_doc)
    match_doc.pop('_id', None)
    return match_doc


@api_router.delete("/player/match-calendar/{match_id}")
async def delete_match_from_calendar(match_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    result = await db.match_calendar.delete_one({"id": match_id, "player_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Match not found")
    return {"message": "Match deleted"}


@api_router.get("/players/{player_id}/match-calendar")
async def get_player_match_calendar_public(player_id: str, current_user: dict = Depends(get_current_user)):
    """Clubs, colleges, academies, agents, specialists and federations can view player upcoming matches"""
    if current_user['role'] not in ['club', 'federation', 'admin', 'college', 'academy', 'agent', 'specialist', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    
    matches = await db.match_calendar.find({"player_id": player_id}, {"_id": 0}).sort("match_date", 1).to_list(100)
    return matches


# ============ CHAT & VIDEO ADMIN ENDPOINTS ============
@api_router.post("/admin/chat/create")
async def create_chat_room_admin(
    player_id: str,
    club_id: str,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """Admin creates a chat room between player and club"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    # Get player and org info (club, specialist, agent, federation, college, analyst, college_agency)
    player = await db.players.find_one({"user_id": player_id}, {"_id": 0})
    club = (
        await db.clubs.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.specialists.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.agents.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.federations.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.colleges.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.college_agencies.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.analysts.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.users.find_one({"user_id": club_id}, {"_id": 0})
    )

    if not player or not club:
        raise HTTPException(status_code=404, detail="Player or club not found")

    room_id = f"chat_{player_id}_{club_id}_{uuid.uuid4().hex[:8]}"
    room = await chat_room_manager.create_chat_room(
        room_id,
        player_id,
        club_id,
        player.get('name', 'Unknown Player'),
        club.get('name', 'Unknown Club'),
        current_user['user_id']
    )
    
    # Notify the org that their chat room is ready
    try:
        org_email = await get_user_email(club_id)
        if org_email:
            background_tasks.add_task(
                send_chat_request_accepted,
                org_email,
                club.get("name", ""),
                player.get("name", "The player")
            )
    except Exception as e:
        logger.error(f"Failed to schedule chat room ready email: {e}")

    return {
        "room_id": room.id,
        "player_name": room.player_name,
        "club_name": room.club_name,
        "created_at": room.created_at
    }

@api_router.get("/admin/chat/rooms")
async def get_all_chat_rooms(current_user: dict = Depends(get_current_user)):
    """Admin gets all chat rooms"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    rooms = await chat_room_manager.get_all_chat_rooms()
    return [
        {
            "id": r.id,
            "player_name": r.player_name,
            "club_name": r.club_name,
            "created_at": r.created_at,
            "message_count": len(r.messages),
            "is_active": r.is_active
        }
        for r in rooms
    ]

@api_router.get("/admin/chat/rooms/{room_id}/messages")
async def get_chat_room_messages(room_id: str, current_user: dict = Depends(get_current_user)):
    """Admin views chat room messages"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    room = await chat_room_manager.get_chat_room(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Chat room not found")
    
    return {
        "room_id": room.id,
        "player_name": room.player_name,
        "club_name": room.club_name,
        "messages": [m.model_dump() for m in room.messages]
    }

@api_router.delete("/admin/chat/rooms/{room_id}")
async def delete_chat_room(room_id: str, current_user: dict = Depends(get_current_user)):
    """Admin deletes chat room"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    await chat_room_manager.delete_chat_room(room_id)
    return {"message": "Chat room deleted"}

@api_router.post("/admin/video/create")
async def create_video_session_admin(
    player_id: str,
    club_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Admin creates a video session between player and club"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    # Get player and org info (club, specialist, agent, federation, college, analyst, college_agency)
    player = await db.players.find_one({"user_id": player_id}, {"_id": 0})
    club = (
        await db.clubs.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.specialists.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.agents.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.federations.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.colleges.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.college_agencies.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.analysts.find_one({"user_id": club_id}, {"_id": 0}) or
        await db.users.find_one({"user_id": club_id}, {"_id": 0})
    )

    if not player or not club:
        raise HTTPException(status_code=404, detail="Player or club not found")

    session_id = f"video_{player_id}_{club_id}_{uuid.uuid4().hex[:8]}"
    session = await video_session_manager.create_video_session(
        session_id,
        player_id,
        club_id,
        player.get('name', 'Unknown Player'),
        club.get('name', 'Unknown Club'),
        current_user['user_id']
    )
    
    return {
        "session_id": session.id,
        "player_name": session.player_name,
        "club_name": session.club_name,
        "created_at": session.created_at
    }

@api_router.get("/admin/video/sessions")
async def get_all_video_sessions(current_user: dict = Depends(get_current_user)):
    """Admin gets all video sessions"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    sessions = await video_session_manager.get_all_video_sessions()
    return [
        {
            "id": s.id,
            "player_name": s.player_name,
            "club_name": s.club_name,
            "created_at": s.created_at,
            "is_active": s.is_active,
            "participant_count": len(s.participants)
        }
        for s in sessions
    ]

@api_router.get("/admin/video/sessions/{session_id}")
async def get_video_session_details(session_id: str, current_user: dict = Depends(get_current_user)):
    """Admin views video session details"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    session = await video_session_manager.get_video_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Video session not found")
    
    return {
        "id": session.id,
        "player_name": session.player_name,
        "club_name": session.club_name,
        "created_at": session.created_at,
        "is_active": session.is_active,
        "participants": [
            {
                "user_id": p.user_id,
                "username": p.username,
                "role": p.role,
                "joined_at": p.joined_at.isoformat(),
                "is_observer": p.is_observer
            }
            for p in session.participants
        ]
    }

@api_router.delete("/admin/video/sessions/{session_id}")
async def delete_video_session(session_id: str, current_user: dict = Depends(get_current_user)):
    """Admin deletes video session"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    await video_session_manager.delete_video_session(session_id)
    return {"message": "Video session deleted"}

async def get_user_email(user_id: str) -> str:
    """Look up a user's email from db.users by user_id."""
    try:
        user = await db.users.find_one({"id": user_id}, {"_id": 0, "email": 1})
        return user.get("email", "") if user else ""
    except Exception:
        return ""

# ============ PLAYER/CLUB CHAT & VIDEO ENDPOINTS ============
@api_router.get("/my-chats")
async def get_my_chats(current_user: dict = Depends(get_current_user)):
    """Get chats for current user (player or club)"""
    user_id = current_user['user_id']
    role = current_user['role']
    
    rooms = await chat_room_manager.get_all_chat_rooms()

    if role == 'player':
        my_rooms = [r for r in rooms if r.player_id == user_id]
    elif role == 'academy':
        # Academy sees rooms where one of their players is the player_id
        academy_players = await db.players.find(
            {"academy_id": user_id}, {"_id": 0, "user_id": 1}
        ).to_list(1000)
        academy_player_ids = {p["user_id"] for p in academy_players}
        my_rooms = [r for r in rooms if r.player_id in academy_player_ids]
    else:
        # club, specialist, agent, federation, college, analyst all use club_id
        my_rooms = [r for r in rooms if r.club_id == user_id]

    result = []
    for r in my_rooms:
        item = {
            "id": r.id,
            "other_party": r.club_name if (role == "player" or role == "academy") else r.player_name,
            "last_message": r.messages[-1].model_dump() if r.messages else None,
            "unread_count": 0
        }
        # For players and academies, enrich with org playing level and country
        if (role == "player" or role == "academy") and r.club_id:
            org = None
            org_role = None
            for coll, coll_role in [(db.clubs, "club"), (db.agents, "agent"), (db.specialists, "specialist"), (db.federations, "federation"), (db.colleges, "college")]:
                org = await coll.find_one({"user_id": r.club_id}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1, "specialist_type": 1, "agency_name": 1})
                if org:
                    org_role = coll_role
                    break
            # If found in clubs collection, check whether the user is actually a college
            if org and org_role == "club":
                user_doc = await db.users.find_one({"id": r.club_id}, {"_id": 0, "role": 1})
                if user_doc and user_doc.get("role") == "college":
                    org_role = "college"
            if org:
                org_country = org.get("country", "")
                if org_role == "specialist":
                    item["display_name"] = org.get("name", "Specialist")
                    item["display_label"] = org.get("specialist_type", "Specialist")
                elif org_role == "agent":
                    item["display_name"] = org.get("name") or org.get("agency_name", "Agent")
                    item["display_label"] = "Agent"
                elif org_role == "college":
                    item["display_name"] = org.get("name", "College")
                    item["display_label"] = "College"
                else:
                    playing_level = org.get("playing_level", "")
                    item["display_name"] = None
                    item["display_label"] = f"{playing_level}{(' · ' + org_country) if org_country else ''}"
                item["specialist_type"] = org.get("specialist_type")
        result.append(item)
    # Sort by last message date newest to oldest
    result.sort(key=lambda x: x.get('last_message', {}).get('created_at', '') if x.get('last_message') else '', reverse=True)
    return result

@api_router.get("/chat/{room_id}/messages")
async def get_chat_messages(room_id: str, before: str = None, limit: int = 50, current_user: dict = Depends(get_current_user)):
    """Get paginated messages for a chat room"""
    user_id = current_user["user_id"]
    
    # Verify user belongs to this room
    room = await db.chat_rooms.find_one({"id": room_id}, {"_id": 0})
    if not room:
        raise HTTPException(status_code=404, detail="Chat room not found")
    if current_user["role"] == "academy":
        # Academy can read messages if the room's player belongs to them
        academy_player = await db.players.find_one(
            {"user_id": room.get("player_id"), "academy_id": user_id}, {"_id": 0, "user_id": 1}
        )
        if not academy_player:
            raise HTTPException(status_code=403, detail="Not authorized")
    elif user_id not in [room.get("player_id"), room.get("club_id")] and current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    
    # Build query - load messages before a given timestamp for pagination
    query = {"room_id": room_id}
    if before:
        query["timestamp"] = {"$lt": before}
    
    messages = await db.chat_messages.find(
        query, {"_id": 0}
    ).sort("timestamp", -1).limit(limit).to_list(limit)
    
    # Reverse to get chronological order
    messages.reverse()
    
    return {
        "messages": messages,
        "has_more": len(messages) == limit
    }

@api_router.get("/my-videos")
async def get_my_videos(current_user: dict = Depends(get_current_user)):
    """Get video sessions for current user (player or club)"""
    user_id = current_user['user_id']
    role = current_user['role']
    
    sessions = await video_session_manager.get_all_video_sessions()
    
    if role == 'player':
        my_sessions = [s for s in sessions if s.player_id == user_id]
    elif role == 'club':
        my_sessions = [s for s in sessions if s.club_id == user_id]
    else:
        my_sessions = []
    
    return [
        {
            "id": s.id,
            "other_party": s.club_name if role == 'player' else s.player_name,
            "created_at": s.created_at,
            "is_active": s.is_active
        }
        for s in my_sessions
    ]


# ============ CHAT REQUEST ENDPOINTS ============
@api_router.post("/chat-requests", response_model=dict)
async def create_chat_request(
    request_data: ChatRequestCreate,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """Club, Agent, or Specialist creates a chat request to connect with a player"""
    role = current_user['role']
    if role not in ['club', 'agent', 'specialist', 'college', 'federation', 'college_agency']:
        raise HTTPException(status_code=403, detail="Only clubs, colleges, agents, and specialists can request chats")
    
    # Specialists must include a message explaining their services
    if role == 'specialist' and not request_data.message:
        raise HTTPException(status_code=400, detail="Specialists must include a message describing the services they offer")
    
    # Check if there's already a pending or accepted request from this requester
    existing = await db.chat_requests.find_one({
        "requester_id": current_user['user_id'],
        "player_id": request_data.player_id,
        "status": {"$in": ["pending", "accepted"]}
    }, {"_id": 0})
    if existing:
        if existing["status"] == "accepted":
            raise HTTPException(status_code=400, detail="You already have an active chat with this player")
        raise HTTPException(status_code=400, detail="A pending request already exists for this player")
    
    # Check if an active chat room already exists between requester and player
    existing_room = await db.chat_rooms.find_one({
        "club_id": current_user['user_id'],
        "player_id": request_data.player_id,
        "is_active": True
    }, {"_id": 0})
    if existing_room:
        raise HTTPException(status_code=400, detail="You already have an active chat with this player")
    
    # Get player info
    player = await db.players.find_one({"user_id": request_data.player_id}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    # Get requester info based on role
    requester = None
    requester_name = "Unknown"
    if role == 'club':
        requester = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown Club') if requester else 'Unknown Club'
    elif role == 'agent':
        requester = await db.agents.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown Agent') if requester else 'Unknown Agent'
    elif role == 'specialist':
        requester = await db.specialists.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown Specialist') if requester else 'Unknown Specialist'
    elif role == 'federation':
        requester = await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown Federation') if requester else 'Unknown Federation'
    elif role == 'college':
        requester = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        if not requester:
            requester = await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown College') if requester else 'Unknown College'
    elif role == 'college_agency':
        requester = await db.college_agencies.find_one({"user_id": current_user['user_id']}, {"_id": 0})
        requester_name = requester.get('name', 'Unknown Agency') if requester else 'Unknown Agency'

    chat_request = {
        "id": str(uuid.uuid4()),
        "player_id": request_data.player_id,
        "requester_id": current_user['user_id'],
        "requester_type": role,
        "player_name": player.get('name', 'Unknown Player'),
        "requester_name": requester_name,
        # Legacy fields for backwards compatibility
        "club_id": current_user['user_id'] if role == 'club' else None,
        "club_name": requester_name if role == 'club' else None,
        "status": "pending",
        "message": request_data.message,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "responded_at": None
    }
    
    await db.chat_requests.insert_one(chat_request)

    # Create notification for player (or their academy if player has no login)
    role_label = role.capitalize()
    # Build descriptive label based on role
    # Specialists show name + type, others show playing level only
    if role == "specialist" and requester:
        specialist_type = requester.get("specialist_type", "Specialist")
        notification_label = f"{requester_name} ({specialist_type})"
    elif requester:
        playing_level = requester.get("playing_level") or requester.get("league_level") or role.capitalize()
        notification_label = playing_level
    else:
        notification_label = role.capitalize()

    # Route notification to academy if player belongs to one
    notify_user_id = player.get("academy_id") or request_data.player_id

    await db.notifications.insert_one({
        "id": str(uuid.uuid4()),
        "user_id": notify_user_id,
        "type": "chat_request",
        "title": f"New Chat Request",
        "message": f"{notification_label} wants to connect with {player.get('name', 'your player')}",
        "reference_id": chat_request["id"],
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    # Admin notification
    await db.notifications.insert_one({
        "id": str(uuid.uuid4()),
        "user_id": "admin-001",
        "type": "chat_request",
        "title": f"New Chat Request ({role_label})",
        "message": f"A {role_label} requests to chat with a player",
        "reference_id": chat_request["id"],
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    
    # Email notification to player
    try:
        player_email = player.get("email") or await get_user_email(request_data.player_id)
        if player_email:
            background_tasks.add_task(
                send_chat_request_received,
                player_email,
                player.get("name", "Player"),
                requester_name,
                role.capitalize()
            )
    except Exception as e:
        logger.error(f"Failed to schedule chat request email: {e}")

    # Email notification to admin
    try:
        admin_email = os.environ.get("ADMIN_EMAIL")
        if admin_email:
            background_tasks.add_task(
                send_admin_new_chat_request,
                admin_email,
                requester_name,
                role.capitalize(),
                player.get("name", "Unknown Player")
            )
    except Exception as e:
        logger.error(f"Failed to schedule admin chat request email: {e}")

    return {"message": "Chat request sent successfully", "request_id": chat_request["id"]}


@api_router.get("/chat-requests/my", response_model=List[dict])
async def get_my_chat_requests(current_user: dict = Depends(get_current_user)):
    """Get chat requests for the current user (player sees incoming, others see outgoing)"""
    user_id = current_user['user_id']
    role = current_user['role']
    
    if role == 'player':
        requests = await db.chat_requests.find({"player_id": user_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
        # Enrich with requester org info (playing level/league)
        enriched = []
        for req in requests:
            requester_id = req.get("requester_id")
            org = None
            for coll in [db.clubs, db.agents, db.specialists, db.federations]:
                org = await coll.find_one({"user_id": requester_id}, {"_id": 0, "name": 1, "playing_level": 1, "league_level": 1, "agency_name": 1, "country": 1, "specialist_type": 1})
                if org:
                    break
            if org:
                requester_role = req.get("requester_type", "club")
                org_country = org.get("country", "")
                if requester_role == "specialist":
                    req["display_name"] = org.get("name", "Specialist")
                    req["display_label"] = org.get("specialist_type", "Specialist")
                elif requester_role == "agent":
                    req["display_name"] = org.get("name") or org.get("agency_name", "Agent")
                    req["display_label"] = "Agent"
                elif requester_role == "college":
                    req["display_name"] = org.get("name", "College")
                    req["display_label"] = "College"
                else:
                    playing_level = org.get("playing_level") or org.get("league_level") or requester_role.capitalize()
                    req["display_name"] = None
                    req["display_label"] = f"{playing_level}{(' · ' + org_country) if org_country else ''}"
                req["org_playing_level"] = org.get("playing_level") or org.get("league_level")
                req["org_name"] = org.get("name") or org.get("agency_name")
                req["org_country"] = org_country
                req["specialist_type"] = org.get("specialist_type")
            enriched.append(req)
        return enriched
    elif role in ['club', 'agent', 'specialist', 'college', 'federation', 'college_agency']:
        requests = await db.chat_requests.find({"requester_id": user_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    elif role == 'academy':
        # Incoming requests for any player in this academy
        academy_players = await db.players.find({"academy_id": user_id}, {"_id": 0, "user_id": 1, "name": 1}).to_list(1000)
        player_ids = [p["user_id"] for p in academy_players]
        if not player_ids:
            return []
        player_names = {p["user_id"]: p.get("name", "Unknown") for p in academy_players}
        requests = await db.chat_requests.find({"player_id": {"$in": player_ids}}, {"_id": 0}).sort("created_at", -1).to_list(500)
        for req in requests:
            req["player_display_name"] = player_names.get(req.get("player_id"), "Unknown Player")
        return requests
    else:
        return []

    return requests


@api_router.put("/chat-requests/{request_id}/respond")
async def respond_to_chat_request(
    request_id: str,
    response: ChatRequestResponse,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """Player (or their academy) responds to a chat request (accept or reject)"""
    if current_user['role'] not in ['player', 'academy']:
        raise HTTPException(status_code=403, detail="Only players or academies can respond to chat requests")

    if current_user['role'] == 'academy':
        chat_request = await db.chat_requests.find_one({"id": request_id, "status": "pending"}, {"_id": 0})
        if not chat_request:
            raise HTTPException(status_code=404, detail="Chat request not found or already responded")
        academy_player = await db.players.find_one(
            {"user_id": chat_request["player_id"], "academy_id": current_user['user_id']}, {"_id": 0}
        )
        if not academy_player:
            raise HTTPException(status_code=403, detail="This player does not belong to your academy")
    else:
        chat_request = await db.chat_requests.find_one({
            "id": request_id,
            "player_id": current_user['user_id'],
            "status": "pending"
        }, {"_id": 0})
        if not chat_request:
            raise HTTPException(status_code=404, detail="Chat request not found or already responded")
    
    if response.status not in ['accepted', 'rejected']:
        raise HTTPException(status_code=400, detail="Invalid response status")
    
    await db.chat_requests.update_one(
        {"id": request_id},
        {"$set": {
            "status": response.status,
            "responded_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    
    player = await db.players.find_one({"user_id": chat_request['player_id']}, {"_id": 0})
    player_name = player.get('name', 'Unknown Player') if player else 'Unknown Player'

    # Get requester info - support both new and legacy format
    requester_name = chat_request.get('requester_name') or chat_request.get('club_name', 'Unknown')
    requester_type = chat_request.get('requester_type', 'club')
    requester_id = chat_request.get('requester_id') or chat_request.get('club_id')
    
    if response.status == 'accepted':
        # Notify admin to create the chat room
        await db.notifications.insert_one({
            "id": str(uuid.uuid4()),
            "user_id": "admin-001",
            "type": "chat_request_accepted",
            "title": "Chat Request Accepted",
            "message": f"A player accepted a chat request from a {requester_type}. Please create the chat room.",
            "reference_id": request_id,
            "player_id": chat_request['player_id'],
            "requester_id": requester_id,
            "requester_type": requester_type,
            # Legacy fields
            "club_id": chat_request.get('club_id'),
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat()
        })
        # Email notification to admin
        try:
            admin_email = os.environ.get("ADMIN_EMAIL")
            if admin_email:
                background_tasks.add_task(
                    send_admin_chat_request_accepted,
                    admin_email,
                    player_name,
                    requester_name
                )
        except Exception as e:
            logger.error(f"Failed to schedule admin chat accepted email: {e}")
        return {"message": "Chat request accepted. Admin will create the chat room."}
    else:
        # Notify admin about rejection
        await db.notifications.insert_one({
            "id": str(uuid.uuid4()),
            "user_id": "admin-001",
            "type": "chat_request_rejected",
            "title": "Chat Request Rejected",
            "message": f"A player rejected a chat request from a {requester_type}",
            "reference_id": request_id,
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat()
        })

        # Notify requester about rejection
        if requester_id:
            # Get player name
            player_doc = await db.players.find_one({"user_id": chat_request.get("player_id")}, {"_id": 0, "name": 1})
            player_name = player_doc.get("name", "The player") if player_doc else "The player"
            await db.notifications.insert_one({
                "id": str(uuid.uuid4()),
                "user_id": requester_id,
                "type": "chat_request_rejected",
                "title": "Chat Request Update",
                "message": f"{player_name} has declined your chat request",
                "reference_id": request_id,
                "read": False,
                "created_at": datetime.now(timezone.utc).isoformat()
            })
            # Email notification to requester
            try:
                requester_email = await get_user_email(requester_id)
                if requester_email:
                    background_tasks.add_task(send_chat_request_declined, requester_email, requester_name, player_name)
            except Exception as e:
                logger.error(f"Failed to schedule chat declined email: {e}")

        return {"message": "Chat request rejected"}


@api_router.get("/admin/chat-requests", response_model=List[dict])
async def get_all_chat_requests(current_user: dict = Depends(get_current_user)):
    """Admin gets all chat requests"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    requests = await db.chat_requests.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    enriched = []
    for req in requests:
        # Always show real org name for admin (bypass anonymization)
        requester_id = req.get("requester_id")
        org = None
        for coll in [db.clubs, db.agents, db.specialists, db.federations, db.colleges, db.college_agencies]:
            org = await coll.find_one({"user_id": requester_id}, {"_id": 0, "name": 1, "playing_level": 1, "agency_name": 1})
            if org:
                break
        if org:
            req["org_name"] = org.get("name") or org.get("agency_name", "Unknown")
            req["org_playing_level"] = org.get("playing_level")

        # Get player name
        player = await db.players.find_one({"user_id": req.get("player_id")}, {"_id": 0, "name": 1})
        if player:
            req["player_name"] = player.get("name")

        # Get related opportunity if any
        opp_id = req.get("opportunity_id")
        if opp_id:
            opp = await db.opportunities.find_one({"id": opp_id}, {"_id": 0, "position": 1, "league_level": 1, "country": 1, "club_name": 1})
            if opp:
                req["opportunity_label"] = f"{opp.get('position', '')} — {opp.get('league_level', '')} ({opp.get('country', '')})"

        enriched.append(req)
    return enriched


@api_router.get("/notifications", response_model=List[dict])
async def get_notifications(current_user: dict = Depends(get_current_user)):
    """Get notifications for the current user"""
    notifications = await db.notifications.find(
        {"user_id": current_user['user_id']},
        {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    return notifications


@api_router.put("/notifications/{notification_id}/read")
async def mark_notification_read(notification_id: str, current_user: dict = Depends(get_current_user)):
    """Mark a notification as read"""
    await db.notifications.update_one(
        {"id": notification_id, "user_id": current_user['user_id']},
        {"$set": {"read": True}}
    )
    return {"message": "Notification marked as read"}


@api_router.get("/notifications/unread-count")
async def get_unread_count(current_user: dict = Depends(get_current_user)):
    """Get count of unread notifications"""
    count = await db.notifications.count_documents({
        "user_id": current_user['user_id'],
        "read": False
    })
    return {"count": count}


# ============ PLAYER MATCHING ENDPOINTS ============
# Track benchmark generation status
benchmark_generation_status = {"running": False, "started_at": None, "error": None}

@api_router.get("/available-leagues")
async def get_available_leagues():
    """Get list of available leagues for opportunity selection"""
    return {"leagues": AVAILABLE_LEAGUES}


async def run_benchmark_generation_background():
    """Background task to generate benchmark data"""
    global benchmark_generation_status
    try:
        benchmark_generation_status["running"] = True
        benchmark_generation_status["started_at"] = datetime.now(timezone.utc).isoformat()
        benchmark_generation_status["error"] = None
        
        # Run the heavy scraping operation
        result = await generate_benchmark_data(db, DEFAULT_LEAGUES)
        
        benchmark_generation_status["running"] = False
        benchmark_generation_status["last_result"] = result
        return result
    except Exception as e:
        benchmark_generation_status["running"] = False
        benchmark_generation_status["error"] = str(e)
        raise


@api_router.post("/admin/generate-benchmark")
async def admin_generate_benchmark(
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user)
):
    """Admin generates/updates benchmark data from Transfermarkt (runs in background)"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    if benchmark_generation_status["running"]:
        return {
            "message": "Benchmark generation is already in progress",
            "started_at": benchmark_generation_status["started_at"],
            "status": "running"
        }
    
    # Start background task
    background_tasks.add_task(run_benchmark_generation_background)
    
    return {
        "message": "Benchmark generation started in background. This will take 5-10 minutes.",
        "status": "started",
        "check_status_at": "/api/admin/benchmark-generation-status"
    }


@api_router.get("/admin/benchmark-generation-status")
async def get_benchmark_generation_status(current_user: dict = Depends(get_current_user)):
    """Check the status of ongoing benchmark generation"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    return {
        "running": benchmark_generation_status["running"],
        "started_at": benchmark_generation_status.get("started_at"),
        "error": benchmark_generation_status.get("error"),
        "last_result": benchmark_generation_status.get("last_result")
    }


@api_router.get("/admin/benchmark-status")
async def get_benchmark_status(current_user: dict = Depends(get_current_user)):
    """Check if benchmark data exists and when it was generated"""
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    
    benchmark_doc = await db.benchmark_data.find_one({"id": "current_benchmark"}, {"_id": 0, "df_model": 0, "benchmark_role": 0, "benchmark_group": 0, "prod_minmax": 0})
    if not benchmark_doc:
        return {"exists": False, "message": "No benchmark data. Please generate it."}
    
    return {
        "exists": True,
        "generated_at": benchmark_doc.get("generated_at"),
        "leagues": benchmark_doc.get("leagues", []),
        "player_count": benchmark_doc.get("player_count", 0)
    }


@api_router.get("/player/match-scores")
async def get_player_match_scores_endpoint(current_user: dict = Depends(get_current_user)):
    """Get match scores for the current player against all opportunities"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    # Get player profile
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player profile not found")
    
    transfermarkt_url = player.get("transfermarkt_url")
    
    # Get all opportunities
    opportunities = await db.opportunities.find({"status": "published"}, {"_id": 0}).to_list(1000)
    if not opportunities:
        return {"scores": [], "message": "No opportunities available"}
    
    # Get match scores - uses manual benchmarks, Transfermarkt optional
    try:
        scores = await get_player_match_scores(db, transfermarkt_url, opportunities, player_profile=player)
        return {"scores": scores}
    except Exception as e:
        logger.error(f"Failed to calculate match scores: {str(e)}")
        return {"error": str(e), "scores": []}


@api_router.get("/player/match-score/{opportunity_id}")
async def get_single_match_score(opportunity_id: str, current_user: dict = Depends(get_current_user)):
    """Get match score for a specific opportunity"""
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Not a player")
    
    # Get player profile
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player profile not found")
    
    transfermarkt_url = player.get("transfermarkt_url")
    if not transfermarkt_url:
        return {"error": "Please add your Transfermarkt profile URL to get match scores"}
    
    # Get opportunity
    opportunity = await db.opportunities.find_one({"id": opportunity_id}, {"_id": 0})
    if not opportunity:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    
    # Load benchmark data
    benchmark_data = await load_benchmark_data(db)
    if not benchmark_data:
        return {"error": "Benchmark data not available. Please ask admin to generate it."}
    
    try:
        player_dict = build_player_dict_from_transfermarkt_url(transfermarkt_url)
        match_score = calculate_match_score_for_opportunity(
            player_dict=player_dict,
            opportunity_league=opportunity.get("league_level", "USL Championship"),
            opportunity_position=opportunity.get("position", ""),
            benchmark_data=benchmark_data
        )
        return {
            "opportunity_id": opportunity_id,
            **match_score
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to calculate match score: {str(e)}")


# ============ CHATBOT ENDPOINTS ============

class ChatbotQuery(BaseModel):
    message: str
    session_id: Optional[str] = None

class ChatbotResponse(BaseModel):
    action: str
    response: Optional[str] = None
    results: Optional[List[dict]] = None
    criteria: Optional[dict] = None

# Store chatbot sessions per user
chatbot_sessions: Dict[str, SoccerMatchChatbot] = {}

@api_router.post("/chatbot/query", response_model=ChatbotResponse)
async def chatbot_query(
    query: ChatbotQuery,
    current_user: dict = Depends(get_current_user)
):
    """Process a natural language query through the AI chatbot"""
    user_id = current_user["user_id"]
    user_role = current_user["role"]
    
    # Get or create chatbot session for this user
    session_key = query.session_id or user_id
    if session_key not in chatbot_sessions:
        chatbot_sessions[session_key] = SoccerMatchChatbot(session_id=session_key)
    
    chatbot = chatbot_sessions[session_key]
    
    try:
        # Process the query through the LLM
        result = await chatbot.process_query(query.message, user_role)
        
        action = result.get("action", "conversation")
        
        if action == "search_players":
            # Execute player search
            criteria = result.get("criteria", {})
            players = await search_players_from_criteria(db, criteria)
            formatted = format_player_results(players)
            return ChatbotResponse(
                action="search_players",
                response=formatted,
                results=players[:10],
                criteria=criteria
            )
        
        elif action == "search_opportunities":
            # Execute opportunity search
            criteria = result.get("criteria", {})
            opportunities = await search_opportunities_from_criteria(db, criteria)
            formatted = format_opportunity_results(opportunities)
            return ChatbotResponse(
                action="search_opportunities",
                response=formatted,
                results=opportunities[:10],
                criteria=criteria
            )
        
        elif action == "error":
            return ChatbotResponse(
                action="error",
                response=result.get("response", "Une erreur s'est produite")
            )
        
        else:
            # Regular conversation response
            return ChatbotResponse(
                action="conversation",
                response=result.get("response", "")
            )
    
    except Exception as e:
        logger.error(f"Chatbot error: {e}")
        return ChatbotResponse(
            action="error",
            response=f"DÃ©solÃ©, une erreur s'est produite: {str(e)}"
        )


@api_router.delete("/chatbot/session")
async def clear_chatbot_session(
    current_user: dict = Depends(get_current_user)
):
    """Clear the chatbot session for the current user"""
    user_id = current_user["user_id"]
    if user_id in chatbot_sessions:
        del chatbot_sessions[user_id]
    return {"success": True, "message": "Session cleared"}


# ============ SCOUTING ENDPOINTS ============

# --- Scouting Notes ---
@api_router.post("/scouting/notes", response_model=ScoutingNote)
async def create_scouting_note(note: ScoutingNoteCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    org = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    author_name = org.get("name", current_user.get("email", "Unknown")) if org else current_user.get("email", "Unknown")
    note_doc = {
        "id": str(uuid.uuid4()),
        "player_id": note.player_id,
        "author_id": current_user['user_id'],
        "author_name": author_name,
        "content": note.content,
        "visibility": note.visibility,
        "shared_with": note.shared_with,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.scouting_notes.insert_one(note_doc)
    return ScoutingNote(**note_doc)

@api_router.get("/scouting/notes/{player_id}")
async def get_scouting_notes(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    notes = await db.scouting_notes.find({
        "player_id": player_id,
        "$or": [
            {"author_id": current_user['user_id']},
            {"visibility": "org"},
            {"shared_with": current_user['user_id']}
        ]
    }, {"_id": 0}).sort("created_at", -1).to_list(100)
    return notes

@api_router.put("/scouting/notes/{note_id}")
async def update_scouting_note(note_id: str, update: ScoutingNoteUpdate, current_user: dict = Depends(get_current_user)):
    note = await db.scouting_notes.find_one({"id": note_id, "author_id": current_user['user_id']})
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.scouting_notes.update_one({"id": note_id}, {"$set": update_data})
    return {"message": "Updated"}

@api_router.delete("/scouting/notes/{note_id}")
async def delete_scouting_note(note_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.scouting_notes.delete_one({"id": note_id, "author_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Note not found")
    return {"message": "Deleted"}

# --- Post Mortems ---
@api_router.post("/scouting/post-mortems", response_model=PostMortem)
async def create_post_mortem(pm: PostMortemCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    org = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    author_name = org.get("name", current_user.get("email", "Unknown")) if org else current_user.get("email", "Unknown")
    pm_doc = {
        "id": str(uuid.uuid4()),
        "author_id": current_user['user_id'],
        "author_name": author_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **pm.model_dump()
    }
    await db.post_mortems.insert_one(pm_doc)
    return PostMortem(**pm_doc)

@api_router.get("/scouting/post-mortems/{player_id}")
async def get_post_mortems(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    pms = await db.post_mortems.find({
        "player_id": player_id,
        "$or": [
            {"author_id": current_user['user_id']},
            {"visibility": "org"},
            {"shared_with": current_user['user_id']}
        ]
    }, {"_id": 0}).sort("created_at", -1).to_list(100)
    return pms

@api_router.put("/scouting/post-mortems/{pm_id}")
async def update_post_mortem(pm_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    pm = await db.post_mortems.find_one({"id": pm_id, "author_id": current_user['user_id']})
    if not pm:
        raise HTTPException(status_code=404, detail="Report not found")
    update.pop("id", None)
    update.pop("author_id", None)
    update.pop("created_at", None)
    await db.post_mortems.update_one({"id": pm_id}, {"$set": update})
    return {"message": "Updated"}

@api_router.delete("/scouting/post-mortems/{pm_id}")
async def delete_post_mortem(pm_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.post_mortems.delete_one({"id": pm_id, "author_id": current_user['user_id']})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Post-mortem not found")
    return {"message": "Deleted"}

# --- Player Tracking ---
@api_router.post("/scouting/track/{player_id}")
async def track_player(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    existing = await db.tracked_players.find_one({"tracker_id": current_user['user_id'], "player_id": player_id})
    if existing:
        raise HTTPException(status_code=400, detail="Already tracking this player")
    await db.tracked_players.insert_one({
        "id": str(uuid.uuid4()),
        "tracker_id": current_user['user_id'],
        "player_id": player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    return {"message": "Player tracked"}

@api_router.delete("/scouting/track/{player_id}")
async def untrack_player(player_id: str, current_user: dict = Depends(get_current_user)):
    await db.tracked_players.delete_one({"tracker_id": current_user['user_id'], "player_id": player_id})
    return {"message": "Player untracked"}

@api_router.get("/scouting/tracked")
async def get_tracked_players(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'agent', 'analyst', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    tracked = await db.tracked_players.find({"tracker_id": current_user['user_id']}, {"_id": 0}).to_list(1000)
    player_ids = [t["player_id"] for t in tracked]
    players = await db.players.find({"user_id": {"$in": player_ids}, "approved": True}, {"_id": 0}).to_list(1000)
    players = [strip_player_private_info(p) for p in players]
    return players

# --- Scouting Groups ---
@api_router.post("/scouting/groups")
async def create_scouting_group(group: ScoutingGroupCreate, current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    org = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    org_name = org.get("name", "Unknown") if org else "Unknown"
    group_doc = {
        "id": str(uuid.uuid4()),
        "org_id": current_user['user_id'],
        "org_name": org_name,
        "admin_id": current_user['user_id'],
        "name": group.name,
        "description": group.description,
        "members": [current_user['user_id']],
        "invite_token": str(uuid.uuid4()),
        "visibility": group.visibility,
        "players_tracked": [],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.scouting_groups.insert_one(group_doc)
    return group_doc

@api_router.get("/scouting/groups")
async def get_scouting_groups(current_user: dict = Depends(get_current_user)):
    if current_user['role'] not in ['club', 'federation', 'college', 'college_agency']:
        raise HTTPException(status_code=403, detail="Not authorized")
    groups = await db.scouting_groups.find({
        "$or": [
            {"org_id": current_user['user_id']},
            {"members": current_user['user_id']}
        ]
    }, {"_id": 0}).to_list(100)
    return groups

@api_router.get("/scouting/groups/join/{invite_token}")
async def join_scouting_group(invite_token: str, current_user: dict = Depends(get_current_user)):
    group = await db.scouting_groups.find_one({"invite_token": invite_token}, {"_id": 0})
    if not group:
        raise HTTPException(status_code=404, detail="Invalid invite link")
    if current_user['user_id'] not in group['members']:
        await db.scouting_groups.update_one(
            {"invite_token": invite_token},
            {"$push": {"members": current_user['user_id']}}
        )
    return {"message": "Joined group", "group_id": group['id']}

@api_router.delete("/scouting/groups/{group_id}")
async def delete_scouting_group(group_id: str, current_user: dict = Depends(get_current_user)):
    group = await db.scouting_groups.find_one({"id": group_id, "admin_id": current_user['user_id']})
    if not group:
        raise HTTPException(status_code=404, detail="Group not found or not authorized")
    await db.scouting_groups.delete_one({"id": group_id})
    await db.group_messages.delete_many({"group_id": group_id})
    return {"message": "Group deleted"}

@api_router.post("/scouting/groups/{group_id}/track/{player_id}")
async def group_track_player(group_id: str, player_id: str, current_user: dict = Depends(get_current_user)):
    group = await db.scouting_groups.find_one({"id": group_id, "members": current_user['user_id']})
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    await db.scouting_groups.update_one({"id": group_id}, {"$addToSet": {"players_tracked": player_id}})
    return {"message": "Player added to group watchlist"}

# --- Group Messages ---
@api_router.post("/scouting/groups/{group_id}/messages")
async def send_group_message(group_id: str, msg: GroupMessageCreate, current_user: dict = Depends(get_current_user)):
    group = await db.scouting_groups.find_one({"id": group_id, "members": current_user['user_id']})
    if not group:
        raise HTTPException(status_code=403, detail="Not a member of this group")
    org = await db.clubs.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.federations.find_one({"user_id": current_user['user_id']}, {"_id": 0}) or           await db.colleges.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    author_name = org.get("name", current_user.get("email", "Unknown")) if org else current_user.get("email", "Unknown")
    msg_doc = {
        "id": str(uuid.uuid4()),
        "group_id": group_id,
        "author_id": current_user['user_id'],
        "author_name": author_name,
        "content": msg.content,
        "player_id": msg.player_id,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.group_messages.insert_one(msg_doc)
    return msg_doc

@api_router.get("/scouting/groups/{group_id}/messages")
async def get_group_messages(group_id: str, current_user: dict = Depends(get_current_user)):
    group = await db.scouting_groups.find_one({"id": group_id, "members": current_user['user_id']})
    if not group:
        raise HTTPException(status_code=403, detail="Not a member of this group")
    messages = await db.group_messages.find({"group_id": group_id}, {"_id": 0}).sort("created_at", 1).to_list(500)
    return messages



# ============ RECRUITMENT PIPELINE ENDPOINTS ============

PIPELINE_STAGES = [
    "New Application", "Under Review", "Video Reviewed", "Live Scouting",
    "Shortlisted", "Contacted", "Trial Planned", "Negotiation", "Signed", "Rejected"
]

@api_router.get("/pipeline")
async def get_pipeline(current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college", "analyst", "academy", "college_agency"]:
        raise HTTPException(status_code=403, detail="Not authorized")
    pipeline_players = await db.pipeline.find({"org_id": current_user["user_id"]}, {"_id": 0}).to_list(1000)
    # Enrich with player data
    result = []
    for pp in pipeline_players:
        player = await db.players.find_one({"user_id": pp["player_id"]}, {"_id": 0})
        if player:
            pp["player"] = strip_player_private_info(player)
        # Auto-link to opportunity if not set
        if not pp.get("opportunity_id"):
            app = await db.applications.find_one({
                "player_id": pp["player_id"],
                "$or": [{"club_id": current_user["user_id"]}, {"org_id": current_user["user_id"]}]
            }, {"_id": 0})
            if app and app.get("opportunity_id"):
                pp["opportunity_id"] = app["opportunity_id"]
                await db.pipeline.update_one(
                    {"id": pp["id"]},
                    {"$set": {"opportunity_id": app["opportunity_id"]}}
                )
        result.append(pp)
    return result

@api_router.post("/pipeline")
async def add_to_pipeline(data: PipelinePlayerAdd, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college", "analyst", "academy", "college_agency"]:
        raise HTTPException(status_code=403, detail="Not authorized")
    existing = await db.pipeline.find_one({"org_id": current_user["user_id"], "player_id": data.player_id})
    if existing:
        raise HTTPException(status_code=400, detail="Player already in pipeline")
    pp = {
        "id": str(uuid.uuid4()),
        "org_id": current_user["user_id"],
        "player_id": data.player_id,
        "stage": data.stage,
        "priority": data.priority,
        "opportunity_id": data.opportunity_id,
        "scout_assigned": None,
        "internal_rating": None,
        "notes": [],
        "tags": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.pipeline.insert_one(pp)
    pp.pop('_id', None)  # Remove ObjectId before returning
    
    # Notify player they were added to pipeline
    try:
        await create_notification(
            data.player_id,
            "pipeline",
            "🎯 You have been added to a recruitment pipeline",
            {"org_id": current_user["user_id"]}
        )
    except Exception as e:
        print(f"Notification error: {e}")
    
    return pp

@api_router.put("/pipeline/{pipeline_id}")
async def update_pipeline_player(pipeline_id: str, update: PipelinePlayerUpdate, current_user: dict = Depends(get_current_user)):
    pp = await db.pipeline.find_one({"id": pipeline_id, "org_id": current_user["user_id"]})
    if not pp:
        raise HTTPException(status_code=404, detail="Not found")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.pipeline.update_one({"id": pipeline_id}, {"$set": update_data})
    # Notify player of stage change
    if update.stage and update.stage != pp.get("stage"):
        org = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.agents.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) #       await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0}) or               await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        org_name = org.get("name", "An organization") if org else "An organization"
        stage_messages = {
            "Shortlisted": f"{org_name} has shortlisted you!",
            "Contacted": f"{org_name} wants to contact you",
            "Trial Planned": f"{org_name} is planning a trial for you!",
            "Negotiation": f"{org_name} has moved you to negotiation stage!",
            "Signed": f"Congratulations! {org_name} has signed you!",
            "Rejected": f"{org_name} has updated your application status"
        }
        if update.stage in stage_messages:
            await create_notification(
                pp["player_id"],
                "pipeline_update",
                stage_messages[update.stage],
                {"stage": update.stage, "org_id": current_user["user_id"]}
            )
        
        # Sync application status with pipeline stage
        stage_key = update.stage.lower().replace(" ", "_")
        new_status = PIPELINE_STAGE_TO_STATUS.get(stage_key)
        player_label = PIPELINE_STAGE_PLAYER_LABELS.get(stage_key)
        
        if new_status:
            # Find and update the application
            await db.applications.update_many(
                {"player_id": pp["player_id"], "club_id": current_user["user_id"]},
                {"$set": {
                    "status": new_status,
                    "player_status_label": player_label,
                    "updated_at": datetime.now(timezone.utc).isoformat()
                },
                "$push": {
                    "status_history": {
                        "status": new_status,
                        "label": player_label,
                        "pipeline_stage": update.stage,
                        "changed_at": datetime.now(timezone.utc).isoformat()
                    }
                }}
            )
            
            # Notify player of application status change
            if player_label:
                await create_notification(
                    pp["player_id"],
                    "application_update",
                    f"📋 {player_label}",
                    {"status": new_status, "label": player_label}
                )
    
    return {"message": "Updated"}

@api_router.delete("/pipeline/{pipeline_id}")
async def remove_from_pipeline(pipeline_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.pipeline.delete_one({"id": pipeline_id, "org_id": current_user["user_id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Not found")
    return {"message": "Removed"}

@api_router.post("/pipeline/{pipeline_id}/notes")
async def add_pipeline_note(pipeline_id: str, note: PipelineNote, current_user: dict = Depends(get_current_user)):
    pp = await db.pipeline.find_one({"id": pipeline_id, "org_id": current_user["user_id"]})
    if not pp:
        raise HTTPException(status_code=404, detail="Not found")
    note_doc = {
        "id": str(uuid.uuid4()),
        "content": note.content,
        "type": note.type,
        "author_id": current_user["user_id"],
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.pipeline.update_one(
        {"id": pipeline_id},
        {"$push": {"notes": note_doc}, "$set": {"updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    return note_doc

@api_router.get("/pipeline/stages")
async def get_pipeline_stages():
    return PIPELINE_STAGES


# ============ TRIAL INVITATION ============
class TrialInvitation(BaseModel):
    player_id: str
    trial_date: str
    location: str
    message: Optional[str] = None

@api_router.post("/trial-invitation")
async def send_trial_invitation(invite: TrialInvitation, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college", "analyst", "academy", "college_agency"]:
        raise HTTPException(status_code=403, detail="Not authorized")
    org = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) or \
                   await db.agents.find_one({"user_id": current_user["user_id"]}, {"_id": 0, "name": 1, "playing_level": 1, "country": 1}) #   await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0}) or           await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    org_name = org.get("name", "An organization") if org else "An organization"
    
    invitation = {
        "id": str(uuid.uuid4()),
        "org_id": current_user["user_id"],
        "org_name": org_name,
        "player_id": invite.player_id,
        "trial_date": invite.trial_date,
        "location": invite.location,
        "message": invite.message,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.trial_invitations.insert_one(invitation)
    
    # Notify player
    await create_notification(
        invite.player_id,
        "trial_invitation",
        f"🏆 You have received a trial invitation for {invite.trial_date} at {invite.location}!",
        {"invitation_id": invitation["id"], "org_name": org_name, "trial_date": invite.trial_date, "location": invite.location}
    )
    return {"message": "Trial invitation sent!", "id": invitation["id"]}

@api_router.get("/trial-invitations/my")
async def get_my_trial_invitations(current_user: dict = Depends(get_current_user)):
    if current_user["role"] == "player":
        invites = await db.trial_invitations.find({"player_id": current_user["user_id"]}, {"_id": 0}).sort("created_at", -1).to_list(50)
    else:
        invites = await db.trial_invitations.find({"org_id": current_user["user_id"]}, {"_id": 0}).sort("created_at", -1).to_list(50)
    return invites

@api_router.delete("/trial-invitations/{invite_id}")
async def delete_trial_invitation(invite_id: str, current_user: dict = Depends(get_current_user)):
    result = await db.trial_invitations.delete_one({
        "id": invite_id,
        "$or": [
            {"player_id": current_user["user_id"]},
            {"club_id": current_user["user_id"]}
        ]
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Invitation not found")
    return {"message": "Deleted"}

@api_router.put("/trial-invitations/{invite_id}/respond")
async def respond_to_trial(invite_id: str, response: dict, current_user: dict = Depends(get_current_user)):
    invite = await db.trial_invitations.find_one({"id": invite_id, "player_id": current_user["user_id"]})
    if not invite:
        raise HTTPException(status_code=404, detail="Invitation not found")
    status = response.get("status")
    await db.trial_invitations.update_one({"id": invite_id}, {"$set": {"status": status}})
    # Notify org
    player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    player_name = player.get("name", "A player") if player else "A player"
    await create_notification(
        invite["org_id"],
        "trial_response",
        f"A player {'accepted' if status == 'accepted' else 'declined'} your trial invitation",
        {"invite_id": invite_id, "player_id": current_user["user_id"], "status": status}
    )
    return {"message": "Response sent"}


@api_router.get("/admin/colleges")
async def get_all_colleges(current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    # Colleges are stored in clubs collection with role=college in users
    college_users = await db.users.find({"role": "college"}, {"_id": 0}).to_list(1000)
    college_ids = [u["id"] for u in college_users]
    colleges = await db.clubs.find({"user_id": {"$in": college_ids}}, {"_id": 0}).to_list(1000)
    # Add email from users
    for college in colleges:
        user = next((u for u in college_users if u["id"] == college["user_id"]), None)
        if user:
            college["email"] = user.get("email", "")
    return colleges

@api_router.put("/admin/colleges/{user_id}/approve")
async def approve_college(user_id: str, approval: UserApproval, current_user: dict = Depends(get_current_user)):
    if current_user['role'] != 'admin':
        raise HTTPException(status_code=403, detail="Not an admin")
    result = await db.clubs.update_one({"user_id": user_id}, {"$set": {"approved": approval.approved}})
    if result.modified_count == 0:
        raise HTTPException(status_code=404, detail="College not found")
    # Notify college account
    await create_notification(
        user_id,
        "account_approved",
        "Your college account has been approved! You can now access all features." if approval.approved else "Your college account has been reviewed.",
        {"approved": approval.approved}
    )
    return {"message": "Updated"}


# ============ BADGE & VERIFICATION ENDPOINTS ============

@api_router.get("/admin/players/{user_id}/verification")
async def get_player_verification(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    verification = await db.verifications.find_one({"user_id": user_id}, {"_id": 0})
    if not verification:
        verification = {"user_id": user_id, "verified": player.get("verified", False), "badges": [], "quality_level": None, "quality_score": calculate_quality_score(player), "admin_notes": [], "activity_log": []}
    else:
        if not verification.get("quality_score"):
            verification["quality_score"] = calculate_quality_score(player)
    return {**player, **verification}

@api_router.put("/admin/players/{user_id}/verify")
async def toggle_verification(user_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    verified = data.get("verified", False)
    await db.players.update_one({"user_id": user_id}, {"$set": {"verified": verified}})
    log_entry = {"action": "verification_granted" if verified else "verification_revoked", "admin": current_user["user_id"], "timestamp": datetime.now(timezone.utc).isoformat()}
    await db.verifications.update_one({"user_id": user_id}, {"$set": {"verified": verified, "updated_at": datetime.now(timezone.utc).isoformat()}, "$push": {"activity_log": log_entry}}, upsert=True)
    await create_notification(user_id, "verification_update", "Your profile has been verified by Soccer Match!" if verified else "Your verification status has been updated.", {"verified": verified})
    return {"message": "Updated"}

@api_router.put("/admin/players/{user_id}/badges")
async def update_badge(user_id: str, data: BadgeUpdate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    if data.badge not in AVAILABLE_BADGES:
        raise HTTPException(status_code=400, detail="Invalid badge")
    if data.action == "add":
        op = {"$addToSet": {"badges": data.badge}}
        action_label = f"badge_added:{data.badge}"
    else:
        op = {"$pull": {"badges": data.badge}}
        action_label = f"badge_removed:{data.badge}"
    log_entry = {"action": action_label, "admin": current_user["user_id"], "timestamp": datetime.now(timezone.utc).isoformat()}
    op["$set"] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    op["$push"] = {"activity_log": log_entry}
    await db.verifications.update_one({"user_id": user_id}, op, upsert=True)
    return {"message": "Badge updated"}

@api_router.put("/admin/players/{user_id}/quality")
async def update_quality(user_id: str, data: QualityUpdate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    update = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if data.quality_level is not None:
        if data.quality_level not in QUALITY_LEVELS and data.quality_level != "":
            raise HTTPException(status_code=400, detail="Invalid quality level")
        update["quality_level"] = data.quality_level
    if data.quality_score is not None:
        update["quality_score"] = max(0, min(100, data.quality_score))
    log_entry = {"action": f"quality_updated:{data.quality_level or ''}:{data.quality_score or ''}", "admin": current_user["user_id"], "timestamp": datetime.now(timezone.utc).isoformat()}
    await db.verifications.update_one({"user_id": user_id}, {"$set": update, "$push": {"activity_log": log_entry}}, upsert=True)
    return {"message": "Quality updated"}

@api_router.post("/admin/players/{user_id}/notes")
async def add_admin_note(user_id: str, note: AdminNote, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    note_doc = {"id": str(uuid.uuid4()), "content": note.content, "admin": current_user["user_id"], "created_at": datetime.now(timezone.utc).isoformat()}
    await db.verifications.update_one({"user_id": user_id}, {"$push": {"admin_notes": note_doc}}, upsert=True)
    return note_doc

@api_router.get("/player/verification")
async def get_my_verification(current_user: dict = Depends(get_current_user)):
    verification = await db.verifications.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not verification:
        player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0}) or {}
        return {"user_id": current_user["user_id"], "verified": player.get("verified", False), "badges": [], "quality_level": None, "quality_score": calculate_quality_score(player)}
    return verification




# ============ NEWS FEED ENDPOINTS ============

@api_router.post("/admin/news")
async def create_news_post(post: NewsPostCreate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    news_doc = {
        "id": str(uuid.uuid4()),
        "title": post.title,
        "content": post.content,
        "author": "Soccer Match",
        "target_roles": post.target_roles,
        "pinned": post.pinned,
        "media_url": post.media_url,
        "media_type": post.media_type,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.news.insert_one(news_doc)
    news_doc.pop('_id', None)  # Remove ObjectId
    # Notify users in background (don't await to avoid timeout)
    try:
        users = await db.users.find({"role": {"$in": post.target_roles}}, {"_id": 0}).to_list(1000)
        for user in users[:100]:  # Limit to 100 notifications at a time
            await create_notification(
                user["user_id"],
                "news",
                f"📰 {post.title}",
                {"news_id": news_doc["id"]}
            )
    except Exception as e:
        print(f"Notification error: {e}")
    return news_doc

@api_router.get("/admin/news")
async def get_all_news(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    posts = await db.news.find({}, {"_id": 0}).sort("created_at", -1).to_list(100)
    return posts


@api_router.post("/admin/news/upload-image")
async def upload_news_image(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    if not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="File must be an image")
    import base64, uuid as uuid_module
    contents = await file.read()
    # Limit to 2MB
    if len(contents) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Image must be under 2MB")
    b64 = base64.b64encode(contents).decode("utf-8")
    media_type = file.content_type
    data_url = f"data:{media_type};base64,{b64}"
    # Store in db
    img_doc = {"id": str(uuid_module.uuid4()), "data_url": data_url, "created_at": datetime.now(timezone.utc).isoformat()}
    await db.news_images.insert_one(img_doc)
    return {"url": data_url}

@api_router.put("/admin/news/{news_id}")
async def update_news_post(news_id: str, update: NewsPostUpdate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    await db.news.update_one({"id": news_id}, {"$set": update_data})
    return {"message": "Updated"}

@api_router.post("/admin/news/add-role")
async def migrate_news_add_role(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    role = data.get("role")
    if not role:
        raise HTTPException(status_code=400, detail="role required")
    result = await db.news.update_many({}, {"$addToSet": {"target_roles": role}})
    return {"updated": result.modified_count}

@api_router.delete("/admin/news/{news_id}")
async def delete_news_post(news_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    await db.news.delete_one({"id": news_id})
    return {"message": "Deleted"}

@api_router.put("/admin/news/{news_id}/pin")
async def toggle_pin_news(news_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized")
    post = await db.news.find_one({"id": news_id})
    if not post:
        raise HTTPException(status_code=404, detail="Not found")
    await db.news.update_one({"id": news_id}, {"$set": {"pinned": not post.get("pinned", False)}})
    return {"message": "Updated"}

@api_router.get("/news/public")
async def get_public_news_feed(limit: int = 6):
    posts = await db.news.find({}, {"_id": 0}).sort([("pinned", -1), ("created_at", -1)]).limit(limit).to_list(limit)
    return {"posts": posts}

@api_router.get("/news")
async def get_news_feed(current_user: dict = Depends(get_current_user), page: int = 1, limit: int = 10):
    role = current_user["role"]
    skip = (page - 1) * limit
    total = await db.news.count_documents({"target_roles": role})
    posts = await db.news.find(
        {"target_roles": role},
        {"_id": 0}
    ).sort([("pinned", -1), ("created_at", -1)]).skip(skip).limit(limit).to_list(limit)
    return {"posts": posts, "total": total, "pages": max(1, (total + limit - 1) // limit), "page": page}


# ============ ANALYST ENDPOINTS ============
@api_router.get("/analyst/profile")
async def get_analyst_profile(current_user: dict = Depends(get_current_user)):
    """Get current analyst's profile"""
    if current_user["role"] != "analyst":
        raise HTTPException(status_code=403, detail="Analyst access required")
    
    analyst = await db.analysts.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not analyst:
        raise HTTPException(status_code=404, detail="Analyst profile not found")
    return analyst


@api_router.put("/analyst/profile")
async def update_analyst_profile(
    update: AnalystUpdate,
    current_user: dict = Depends(get_current_user)
):
    """Update analyst profile"""
    if current_user["role"] != "analyst":
        raise HTTPException(status_code=403, detail="Analyst access required")
    
    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    if update_data:
        await db.analysts.update_one(
            {"user_id": current_user["user_id"]},
            {"$set": update_data}
        )
    
    analyst = await db.analysts.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    return analyst


@api_router.get("/analyst/stats")
async def get_analyst_stats(current_user: dict = Depends(get_current_user)):
    """Get analyst's evaluation statistics"""
    if current_user["role"] != "analyst":
        raise HTTPException(status_code=403, detail="Analyst access required")
    
    evaluations = await db.player_evaluations.find(
        {"analyst_id": current_user["user_id"]}
    ).to_list(1000)
    
    total_evaluations = len(evaluations)
    players_evaluated = len(set(e.get("player_id") for e in evaluations))
    
    # Recommendations breakdown
    recommendations = {}
    for e in evaluations:
        rec = e.get("recommendation", "unknown")
        recommendations[rec] = recommendations.get(rec, 0) + 1
    
    return {
        "total_evaluations": total_evaluations,
        "players_evaluated": players_evaluated,
        "recommendations_breakdown": recommendations
    }


# --- Player Evaluation Endpoints ---

@api_router.get("/evaluation/archetypes")
async def get_archetypes():
    """Get all available player archetypes"""
    return PLAYER_ARCHETYPES


@api_router.get("/evaluation/metrics")
async def get_metrics():
    """Get all evaluation metrics"""
    return {
        "technical": TECHNICAL_METRICS,
        "tactical": TACTICAL_METRICS,
        "physical": PHYSICAL_METRICS,
        "mental": MENTAL_METRICS,
        "recommendation_levels": RECOMMENDATION_LEVELS
    }


@api_router.get("/evaluation/players")
async def get_players_for_evaluation(
    current_user: dict = Depends(get_current_user)
):
    """Get list of players available for evaluation"""
    players = await db.players.find(
        {"approved": True},
        {"_id": 0, "user_id": 1, "first_name": 1, "last_name": 1, "name": 1, 
         "position": 1, "nationality": 1, "nationality_2": 1, "date_of_birth": 1,
         "current_club": 1, "profile_picture": 1}
    ).to_list(500)
    
    # Enrich with evaluation count
    for player in players:
        eval_count = await db.player_evaluations.count_documents({"player_id": player.get("user_id")})
        player["evaluations_count"] = eval_count
    
    return players


@api_router.post("/evaluation/create")
async def create_evaluation(
    evaluation_data: PlayerEvaluationCreate,
    current_user: dict = Depends(get_current_user)
):
    """Create a new player evaluation"""
    if current_user["role"] != "analyst":
        raise HTTPException(status_code=403, detail="Only analysts can create evaluations")
    
    # Get analyst name
    analyst = await db.analysts.find_one({"user_id": current_user["user_id"]})
    if not analyst:
        raise HTTPException(status_code=404, detail="Analyst profile not found")
    
    if not analyst.get("approved", False):
        raise HTTPException(status_code=403, detail="Analyst account not yet approved")
    
    # Check if player exists
    player = await db.players.find_one({"user_id": evaluation_data.player_id})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    # Process evaluation data
    evaluation = process_evaluation_data(
        evaluation_data, 
        current_user["user_id"], 
        analyst.get("name", "Unknown Analyst")
    )
    
    # Store in database
    eval_doc = evaluation.model_dump()
    await db.player_evaluations.insert_one(eval_doc)
    
    # Update analyst evaluation count
    await db.analysts.update_one(
        {"user_id": current_user["user_id"]},
        {"$inc": {"evaluations_count": 1}}
    )
    
    # Remove MongoDB _id
    eval_doc.pop("_id", None)
    return eval_doc


@api_router.get("/evaluation/{evaluation_id}")
async def get_evaluation(
    evaluation_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get a specific evaluation by ID"""
    evaluation = await db.player_evaluations.find_one({"id": evaluation_id}, {"_id": 0})
    if not evaluation:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    return evaluation


@api_router.put("/evaluation/{evaluation_id}")
async def update_evaluation(
    evaluation_id: str,
    update_data: dict,
    current_user: dict = Depends(get_current_user)
):
    """Update an existing evaluation (only by the creator)"""
    evaluation = await db.player_evaluations.find_one({"id": evaluation_id})
    if not evaluation:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    
    if evaluation.get("analyst_id") != current_user["user_id"] and current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only the creator can modify this evaluation")
    
    # Update fields
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.player_evaluations.update_one(
        {"id": evaluation_id},
        {"$set": update_data}
    )
    
    updated = await db.player_evaluations.find_one({"id": evaluation_id}, {"_id": 0})
    return updated


@api_router.delete("/evaluation/{evaluation_id}")
async def delete_evaluation(
    evaluation_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Delete an evaluation"""
    evaluation = await db.player_evaluations.find_one({"id": evaluation_id})
    if not evaluation:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    
    if evaluation.get("analyst_id") != current_user["user_id"] and current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not authorized to delete this evaluation")
    
    await db.player_evaluations.delete_one({"id": evaluation_id})
    
    # Decrement analyst count
    await db.analysts.update_one(
        {"user_id": evaluation.get("analyst_id")},
        {"$inc": {"evaluations_count": -1}}
    )
    
    return {"success": True, "message": "Evaluation deleted"}


@api_router.get("/evaluation/{evaluation_id}/export-pdf")
async def export_evaluation_pdf(
    evaluation_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Export evaluation as PDF"""
    from fastapi.responses import Response
    
    evaluation = await db.player_evaluations.find_one({"id": evaluation_id})
    if not evaluation:
        raise HTTPException(status_code=404, detail="Evaluation not found")
    
    # Get player info
    player = await db.players.find_one({"user_id": evaluation.get("player_id")})
    if not player:
        player = {"name": "Unknown Player"}
    
    try:
        pdf_bytes = generate_evaluation_pdf(evaluation, player)
        
        player_name = f"{player.get('first_name', '')}_{player.get('last_name', '')}".strip() or player.get('name', 'player')
        player_name = player_name.replace(' ', '_')
        filename = f"evaluation_{player_name}_{evaluation.get('match_date', 'report')}.pdf"
        
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename={filename}"}
        )
    except Exception as e:
        logger.error(f"PDF generation error: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate PDF: {str(e)}")


# --- Player Evaluations Access (for other roles) ---

@api_router.get("/player/{player_id}/evaluations")
async def get_player_evaluations(
    player_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get all evaluations for a specific player"""
    evaluations = await db.player_evaluations.find(
        {"player_id": player_id},
        {"_id": 0}
    ).sort("match_date", -1).to_list(100)
    
    return evaluations


@api_router.get("/player/{player_id}/evolution")
async def get_player_evolution_data(
    player_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get player's evolution/progression over time"""
    evaluations = await db.player_evaluations.find(
        {"player_id": player_id},
        {"_id": 0}
    ).to_list(100)
    
    evolution = get_player_evolution(evaluations)
    return evolution


@api_router.get("/player/{player_id}/dashboard")
async def get_player_dashboard(
    player_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Get complete player dashboard data"""
    # Get player info
    player = await db.players.find_one({"user_id": player_id}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    
    # Get all evaluations
    evaluations = await db.player_evaluations.find(
        {"player_id": player_id},
        {"_id": 0}
    ).sort("match_date", -1).to_list(100)
    
    # Get most recent evaluation
    latest_evaluation = evaluations[0] if evaluations else None
    
    # Get evolution data
    evolution = get_player_evolution(evaluations)
    
    # Calculate aggregate scores if multiple evaluations
    if len(evaluations) > 1:
        avg_scores = {
            "technical": round(sum(e.get("technical_score", 0) for e in evaluations) / len(evaluations), 1),
            "tactical": round(sum(e.get("tactical_score", 0) for e in evaluations) / len(evaluations), 1),
            "physical": round(sum(e.get("physical_score", 0) for e in evaluations) / len(evaluations), 1),
            "mental": round(sum(e.get("mental_score", 0) for e in evaluations) / len(evaluations), 1),
            "attacking": round(sum(e.get("attacking_score", 0) for e in evaluations) / len(evaluations), 1),
            "defending": round(sum(e.get("defending_score", 0) for e in evaluations) / len(evaluations), 1),
        }
    elif latest_evaluation:
        avg_scores = {
            "technical": latest_evaluation.get("technical_score", 0),
            "tactical": latest_evaluation.get("tactical_score", 0),
            "physical": latest_evaluation.get("physical_score", 0),
            "mental": latest_evaluation.get("mental_score", 0),
            "attacking": latest_evaluation.get("attacking_score", 0),
            "defending": latest_evaluation.get("defending_score", 0),
        }
    else:
        avg_scores = None
    
    # Aggregate archetypes
    all_archetypes = []
    for e in evaluations:
        all_archetypes.extend(e.get("archetypes", []))
    unique_archetypes = list(set(all_archetypes))
    
    # Aggregate strengths/weaknesses
    all_strengths = []
    all_weaknesses = []
    for e in evaluations:
        all_strengths.extend(e.get("top_strengths", []))
        all_weaknesses.extend(e.get("development_areas", []))
    
    # Count frequencies
    from collections import Counter
    top_strengths = [s for s, _ in Counter(all_strengths).most_common(5)]
    top_weaknesses = [w for w, _ in Counter(all_weaknesses).most_common(3)]
    
    return {
        "player": player,
        "evaluations_count": len(evaluations),
        "latest_evaluation": latest_evaluation,
        "average_scores": avg_scores,
        "archetypes": unique_archetypes,
        "top_strengths": top_strengths,
        "development_areas": top_weaknesses,
        "evolution": evolution,
        "all_evaluations": evaluations
    }


# --- Analyst's Evaluations ---

@api_router.get("/analyst/evaluations")
async def get_analyst_evaluations(
    current_user: dict = Depends(get_current_user)
):
    """Get all evaluations created by the current analyst"""
    if current_user["role"] != "analyst":
        raise HTTPException(status_code=403, detail="Analyst access required")
    
    evaluations = await db.player_evaluations.find(
        {"analyst_id": current_user["user_id"]},
        {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    
    # Enrich with player names
    for eval in evaluations:
        player = await db.players.find_one({"user_id": eval.get("player_id")}, {"_id": 0, "first_name": 1, "last_name": 1, "name": 1})
        if player:
            eval["player_name"] = f"{player.get('first_name', '')} {player.get('last_name', '')}".strip() or player.get('name', 'Unknown')
        else:
            eval["player_name"] = "Unknown Player"
    
    return evaluations


# --- Admin Analyst Management ---

@api_router.get("/admin/analysts")
async def get_all_analysts(current_user: dict = Depends(get_current_user)):
    """Get all analysts (admin only)"""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    analysts = await db.analysts.find({}, {"_id": 0}).to_list(1000)
    return analysts


@api_router.put("/admin/analysts/{user_id}/approve")
async def approve_analyst(
    user_id: str,
    approved: bool,
    current_user: dict = Depends(get_current_user)
):
    """Approve or reject an analyst"""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    await db.analysts.update_one(
        {"user_id": user_id},
        {"$set": {"approved": approved}}
    )
    return {"success": True, "approved": approved}


@api_router.delete("/admin/analysts/{user_id}")
async def delete_analyst(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    await db.analysts.delete_one({"user_id": user_id})
    await db.users.delete_one({"user_id": user_id})
    return {"success": True}

@api_router.put("/admin/analysts/{user_id}/verify")
async def verify_analyst(
    user_id: str,
    verified: bool,
    current_user: dict = Depends(get_current_user)
):
    """Verify an analyst's credentials"""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    await db.analysts.update_one(
        {"user_id": user_id},
        {"$set": {"verified": verified}}
    )
    return {"success": True, "verified": verified}


# ============ CHATBOT ENDPOINTS ============

class ChatbotQuery(BaseModel):
    message: str
    session_id: Optional[str] = None

class ChatbotResponse(BaseModel):
    action: str
    response: Optional[str] = None
    results: Optional[List[dict]] = None
    criteria: Optional[dict] = None

# Store chatbot sessions per user
chatbot_sessions: Dict[str, SoccerMatchChatbot] = {}

@api_router.post("/chatbot/query", response_model=ChatbotResponse)
async def chatbot_query(
    query: ChatbotQuery,
    current_user: dict = Depends(get_current_user)
):
    """Process a natural language query through the AI chatbot"""
    user_id = current_user["user_id"]
    user_role = current_user["role"]
    
    # Get or create chatbot session for this user
    session_key = query.session_id or user_id
    if session_key not in chatbot_sessions:
        chatbot_sessions[session_key] = SoccerMatchChatbot(session_id=session_key)
    
    chatbot = chatbot_sessions[session_key]
    
    try:
        # Process the query through the LLM
        result = await chatbot.process_query(query.message, user_role)
        
        action = result.get("action", "conversation")
        
        if action == "search_players":
            # Execute player search
            criteria = result.get("criteria", {})
            players = await search_players_from_criteria(db, criteria)
            formatted = format_player_results(players)
            return ChatbotResponse(
                action="search_players",
                response=formatted,
                results=players[:10],
                criteria=criteria
            )
        
        elif action == "search_opportunities":
            # Execute opportunity search
            criteria = result.get("criteria", {})
            opportunities = await search_opportunities_from_criteria(db, criteria)
            formatted = format_opportunity_results(opportunities)
            return ChatbotResponse(
                action="search_opportunities",
                response=formatted,
                results=opportunities[:10],
                criteria=criteria
            )
        
        elif action == "error":
            return ChatbotResponse(
                action="error",
                response=result.get("response", "Une erreur s'est produite")
            )
        
        else:
            # Regular conversation response
            return ChatbotResponse(
                action="conversation",
                response=result.get("response", "")
            )
    
    except Exception as e:
        logger.error(f"Chatbot error: {e}")
        return ChatbotResponse(
            action="error",
            response=f"DÃ©solÃ©, une erreur s'est produite: {str(e)}"
        )


@api_router.delete("/chatbot/session")
async def clear_chatbot_session(
    current_user: dict = Depends(get_current_user)
):
    """Clear the chatbot session for the current user"""
    user_id = current_user["user_id"]
    if user_id in chatbot_sessions:
        del chatbot_sessions[user_id]
    return {"success": True, "message": "Session cleared"}




@api_router.get("/admin/fix-analyst-profiles")
async def fix_analyst_profiles():
    analysts = await db.users.find({"role": "analyst"}).to_list(100)
    fixed = 0
    for user in analysts:
        uid = str(user.get("user_id") or user.get("_id", ""))
        existing = await db.analysts.find_one({"user_id": uid})
        if not existing:
            await db.analysts.insert_one({
                "user_id": uid,
                "name": user.get("name", ""),
                "email": user.get("email", ""),
                "approved": True,
                "verified": False,
                "evaluations_count": 0,
                "created_at": datetime.now(timezone.utc).isoformat()
            })
            fixed += 1
        else:
            await db.analysts.update_one({"user_id": uid}, {"$set": {"approved": True}})
    return {"fixed": fixed, "total": len(analysts)}


@api_router.get("/admin/fix-analyst/{user_id}")
async def fix_single_analyst(user_id: str):
    existing = await db.analysts.find_one({"user_id": user_id})
    if existing:
        await db.analysts.update_one({"user_id": user_id}, {"$set": {"approved": True}})
        return {"status": "updated", "user_id": user_id}
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        # Try with string _id
        user = {"user_id": user_id, "name": "Analyst", "email": "analyst@analyst.com"}
    await db.analysts.insert_one({
        "user_id": user_id,
        "name": user.get("name", "Analyst"),
        "email": user.get("email", ""),
        "approved": True,
        "verified": False,
        "evaluations_count": 0,
        "created_at": datetime.now(timezone.utc).isoformat()
    })
    return {"status": "created", "user_id": user_id}


# ============ DUPLICATE DETECTION ENDPOINTS ============

def calculate_similarity(p1: dict, p2: dict) -> dict:
    score = 0
    reasons = []
    risk_factors = []
    
    # High risk checks
    if p1.get("phone") and p1.get("phone") == p2.get("phone"):
        score += 40; reasons.append("Same phone number"); risk_factors.append("high")
    if p1.get("email") and p1.get("email") == p2.get("email"):
        score += 40; reasons.append("Same email address"); risk_factors.append("high")
    if p1.get("date_of_birth") and p1.get("date_of_birth") == p2.get("date_of_birth"):
        score += 20; reasons.append("Same date of birth"); risk_factors.append("high")
    
    # Medium risk checks
    if p1.get("profile_picture") and p1.get("profile_picture") == p2.get("profile_picture"):
        score += 25; reasons.append("Same profile photo"); risk_factors.append("medium")
    if p1.get("nationality") and p1.get("nationality") == p2.get("nationality") and p1.get("position") == p2.get("position"):
        score += 10; reasons.append("Same nationality and position"); risk_factors.append("medium")
    if p1.get("height") and p1.get("height") == p2.get("height") and p1.get("weight") == p2.get("weight"):
        score += 10; reasons.append("Same height and weight"); risk_factors.append("medium")
    
    # Name similarity
    name1 = (p1.get("name") or "").lower().strip()
    name2 = (p2.get("name") or "").lower().strip()
    if name1 and name2:
        if name1 == name2:
            score += 30; reasons.append("Identical name"); risk_factors.append("high")
        else:
            # Check partial name match
            parts1 = set(name1.split())
            parts2 = set(name2.split())
            common = parts1 & parts2
            if len(common) >= 2:
                score += 15; reasons.append("Similar name"); risk_factors.append("medium")
            elif len(common) == 1 and len(parts1) > 1:
                score += 5; reasons.append("Partial name match"); risk_factors.append("low")
    
    # Birth year match
    dob1 = p1.get("date_of_birth", "")
    dob2 = p2.get("date_of_birth", "")
    if dob1 and dob2 and dob1 != dob2 and dob1[:4] == dob2[:4]:
        score += 8; reasons.append("Same birth year"); risk_factors.append("medium")
    
    # Determine risk level
    if "high" in risk_factors:
        risk = "high"
    elif "medium" in risk_factors:
        risk = "medium"
    else:
        risk = "low"
    
    return {
        "score": min(score, 100),
        "reasons": reasons,
        "risk": risk
    }

@api_router.get("/admin/duplicates")
async def get_duplicate_profiles(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    players = await db.players.find({}, {"_id": 0}).to_list(1000)
    duplicates = []
    
    for i in range(len(players)):
        for j in range(i + 1, len(players)):
            sim = calculate_similarity(players[i], players[j])
            if sim["score"] >= 20:
                duplicates.append({
                    "id": f"{players[i]['user_id']}_{players[j]['user_id']}",
                    "player1": {
                        "user_id": players[i].get("user_id"),
                        "name": players[i].get("name"),
                        "nationality": players[i].get("nationality"),
                        "position": players[i].get("position"),
                        "date_of_birth": players[i].get("date_of_birth"),
                        "profile_picture": players[i].get("profile_picture"),
                        "created_at": players[i].get("created_at"),
                        "verified": players[i].get("verified", False),
                        "email": players[i].get("email"),
                        "phone": players[i].get("phone"),
                        "height": players[i].get("height"),
                        "weight": players[i].get("weight"),
                        "current_club": players[i].get("current_club"),
                        "playing_level": players[i].get("playing_level"),
                    },
                    "player2": {
                        "user_id": players[j].get("user_id"),
                        "name": players[j].get("name"),
                        "nationality": players[j].get("nationality"),
                        "position": players[j].get("position"),
                        "date_of_birth": players[j].get("date_of_birth"),
                        "profile_picture": players[j].get("profile_picture"),
                        "created_at": players[j].get("created_at"),
                        "verified": players[j].get("verified", False),
                        "email": players[j].get("email"),
                        "phone": players[j].get("phone"),
                        "height": players[j].get("height"),
                        "weight": players[j].get("weight"),
                        "current_club": players[j].get("current_club"),
                        "playing_level": players[j].get("playing_level"),
                    },
                    "similarity_score": sim["score"],
                    "risk": sim["risk"],
                    "reasons": sim["reasons"],
                })
    
    # Sort by score descending
    duplicates.sort(key=lambda x: x["similarity_score"], reverse=True)
    return duplicates[:100]  # Return top 100

@api_router.post("/admin/duplicates/{duplicate_id}/action")
async def handle_duplicate_action(
    duplicate_id: str,
    action: dict,
    current_user: dict = Depends(get_current_user)
):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    
    action_type = action.get("action")  # dismiss, mark_duplicate, mark_legitimate, add_note
    note = action.get("note", "")
    
    await db.duplicate_actions.update_one(
        {"duplicate_id": duplicate_id},
        {"$set": {
            "duplicate_id": duplicate_id,
            "action": action_type,
            "note": note,
            "admin_id": current_user["user_id"],
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    return {"success": True}

@api_router.get("/admin/duplicates/{duplicate_id}/action")
async def get_duplicate_action(duplicate_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    action = await db.duplicate_actions.find_one({"duplicate_id": duplicate_id}, {"_id": 0})
    return action or {}



fastapi_app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=[
        "https://www.soccer-match.org",
        "https://soccer-match.org",
        "https://www.soccermatch.app",
        "https://soccermatch.app",
        "http://localhost:3000"
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ============ UNREAD MESSAGE REMINDER JOB ============
async def check_unread_messages_job():
    """Hourly job: emails users who have unread messages older than 24h."""
    while True:
        await asyncio.sleep(3600)
        try:
            now = datetime.now(timezone.utc)
            cutoff = (now - timedelta(hours=24)).isoformat()

            rooms = await db.chat_rooms.find({"is_active": True}, {"_id": 0}).to_list(1000)
            for room in rooms:
                room_id = room["id"]
                player_id = room.get("player_id")
                club_id = room.get("club_id")
                last_read = room.get("last_read", {})
                last_unread_email = room.get("last_unread_email", {})

                for user_id, other_id, recipient_name, sender_name in [
                    (player_id, club_id, room.get("player_name", ""), room.get("club_name", "")),
                    (club_id, player_id, room.get("club_name", ""), room.get("player_name", "")),
                ]:
                    if not user_id or not other_id:
                        continue

                    user_last_read = last_read.get(user_id, "1970-01-01T00:00:00+00:00")

                    # Messages from the other person that are unread AND have been waiting >24h
                    unread_count = await db.chat_messages.count_documents({
                        "room_id": room_id,
                        "sender_id": other_id,
                        "timestamp": {"$gt": user_last_read, "$lt": cutoff}
                    })
                    if unread_count == 0:
                        continue

                    # Skip if we already sent a reminder in the last 24h for this room/user
                    last_email_ts = last_unread_email.get(user_id, "")
                    if last_email_ts and last_email_ts > cutoff:
                        continue

                    user_email = await get_user_email(user_id)
                    if not user_email:
                        continue

                    try:
                        await send_unread_messages_reminder(user_email, recipient_name or "there", unread_count, sender_name or "Someone")
                        await db.chat_rooms.update_one(
                            {"id": room_id},
                            {"$set": {f"last_unread_email.{user_id}": now.isoformat()}}
                        )
                        logger.info(f"Unread reminder sent to {user_id} for room {room_id} ({unread_count} messages)")
                    except Exception as e:
                        logger.error(f"Failed to send unread reminder to {user_id}: {e}")

        except Exception as e:
            logger.error(f"check_unread_messages_job error: {e}")


async def check_unviewed_applications_job():
    """Daily job: emails orgs that have unviewed (submitted) applications older than 24h."""
    while True:
        await asyncio.sleep(86400)
        try:
            now = datetime.now(timezone.utc)
            cutoff = (now - timedelta(hours=24)).isoformat()

            # Aggregate submitted apps older than 24h, grouped by org
            pipeline = [
                {"$match": {"status": "submitted", "created_at": {"$lt": cutoff}}},
                {"$group": {"_id": "$club_id", "count": {"$sum": 1}}}
            ]
            results = await db.applications.aggregate(pipeline).to_list(None)

            for item in results:
                org_id = item["_id"]
                count = item["count"]
                if not org_id:
                    continue

                # Look up org doc to get name and last email timestamp
                clubs_doc = await db.clubs.find_one(
                    {"user_id": org_id},
                    {"_id": 0, "last_unviewed_app_email": 1, "club_name": 1, "name": 1}
                )
                agency_doc = None if clubs_doc else await db.college_agencies.find_one(
                    {"user_id": org_id},
                    {"_id": 0, "last_unviewed_app_email": 1, "name": 1, "agency_name": 1}
                )
                org_doc = clubs_doc or agency_doc
                target_collection = db.clubs if clubs_doc else db.college_agencies

                if org_doc:
                    last_sent = org_doc.get("last_unviewed_app_email", "")
                    if last_sent and last_sent > cutoff:
                        continue  # Already notified in the last 24h
                    org_name = org_doc.get("club_name") or org_doc.get("name") or org_doc.get("agency_name") or "there"
                else:
                    org_name = "there"

                org_email = await get_user_email(org_id)
                if not org_email:
                    continue

                try:
                    await send_unviewed_applications_digest(org_email, org_name, count)
                    await target_collection.update_one(
                        {"user_id": org_id},
                        {"$set": {"last_unviewed_app_email": now.isoformat()}}
                    )
                    logger.info(f"Unviewed applications digest sent to {org_id} ({count} unviewed)")
                except Exception as e:
                    logger.error(f"Failed to send unviewed applications digest to {org_id}: {e}")

        except Exception as e:
            logger.error(f"check_unviewed_applications_job error: {e}")


# Socket.IO Event Handlers
@sio.event
async def connect(sid, environ):
    logger.info(f"Client connected: {sid}")

@sio.event
async def disconnect(sid):
    logger.info(f"Client disconnected: {sid}")
    # Clean up chat room presence
    if sid in _sid_to_room_user:
        room_id, user_id = _sid_to_room_user.pop(sid)
        if room_id in _room_active_users:
            _room_active_users[room_id].discard(user_id)
            if not _room_active_users[room_id]:
                del _room_active_users[room_id]
    # Clean up video session if user was in one
    for session_id, session in video_session_manager.active_sessions.items():
        for participant in session.participants:
            if video_session_manager.socket_to_session.get(sid) == session_id:
                video_session_manager.remove_participant(session_id, participant.user_id)
                await sio.emit('participant_left', {
                    'session_id': session_id,
                    'user_id': participant.user_id
                }, room=session_id, skip_sid=sid)
                break

@sio.event
async def join_chat_room(sid, data):
    """Join a chat room"""
    room_id = data.get('room_id')
    user_id = data.get('user_id')
    if room_id:
        await sio.enter_room(sid, room_id)
        logger.info(f"User {user_id} joined chat room {room_id}")
        # Track presence for real-time email suppression
        if user_id:
            _room_active_users.setdefault(room_id, set()).add(user_id)
            _sid_to_room_user[sid] = (room_id, user_id)
            # Persist last_read so the unread reminder job knows messages were seen
            await db.chat_rooms.update_one(
                {"id": room_id},
                {"$set": {f"last_read.{user_id}": datetime.now(timezone.utc).isoformat()}}
            )
        
        room = await chat_room_manager.get_chat_room(room_id)
        
        if room:
            
            await sio.emit('previous_messages', {
                'messages': [m.model_dump() for m in room.messages[-50:]]
            }, room=sid)

@sio.event
async def send_chat_message(sid, data):
    """Send chat message"""
    room_id = data.get('room_id')
    sender_id = data.get('sender_id')
    sender_name = data.get('sender_name')
    sender_role = data.get('sender_role', 'unknown')
    message_text = data.get('message')
    
    if room_id and sender_id and message_text:
        # Check messaging limits for free players (3 free messages across all chats)
        FREE_MESSAGE_LIMIT = 3
        if sender_role == 'player':
            player = await db.players.find_one({"user_id": sender_id}, {"_id": 0})
            is_premium = player.get("is_premium", False) if player else False

            if not is_premium:
                used = player.get("free_messages_used", 0) if player else 0
                if used >= FREE_MESSAGE_LIMIT:
                    await sio.emit('message_blocked', {
                        'room_id': room_id,
                        'reason': 'free_limit_reached'
                    }, room=sid)
                    return
        
        message = ChatMessage(
            id=str(uuid.uuid4()),
            room_id=room_id,
            sender_id=sender_id,
            sender_name=sender_name,
            sender_role=sender_role,
            message=message_text,
            timestamp=datetime.now(timezone.utc).isoformat()
        )
        
        await chat_room_manager.add_message(room_id, message)

        # Broadcast to all in room
        await sio.emit('new_chat_message', message.model_dump(), room=room_id)

        # Track free message usage and notify player of remaining count
        if sender_role == 'player':
            player = await db.players.find_one({"user_id": sender_id}, {"_id": 0})
            if player and not player.get("is_premium", False):
                new_used = player.get("free_messages_used", 0) + 1
                await db.players.update_one({"user_id": sender_id}, {"$set": {"free_messages_used": new_used}})
                remaining = FREE_MESSAGE_LIMIT - new_used
                await sio.emit('messages_remaining', {
                    'remaining': remaining,
                    'limit': FREE_MESSAGE_LIMIT
                }, room=sid)

        # Email notification to the other participant only if they are not currently in this chat room
        try:
            msg_room = await chat_room_manager.get_chat_room(room_id)
            if msg_room:
                recipient_id = msg_room.player_id if sender_id == msg_room.club_id else msg_room.club_id
                recipient_in_room = recipient_id in _room_active_users.get(room_id, set())
                if not recipient_in_room:
                    recipient_email = await get_user_email(recipient_id)
                    if recipient_email:
                        recipient_name = msg_room.player_name if sender_id == msg_room.club_id else msg_room.club_name
                        asyncio.create_task(send_new_chat_message(recipient_email, recipient_name or "there", sender_name or "Someone"))
        except Exception as e:
            logger.error(f"Failed to send new message email: {e}")

@sio.event
async def join_video_session(sid, data):
    """Join video session"""
    session_id = data.get('session_id')
    user_id = data.get('user_id')
    username = data.get('username')
    role = data.get('role')
    is_observer = data.get('is_observer', False)
    
    if session_id:
        await sio.enter_room(sid, session_id)
        video_session_manager.socket_to_session[sid] = session_id
        video_session_manager.add_participant(session_id, user_id, username, role, is_observer)
        
        # Notify others
        session = await video_session_manager.get_video_session(session_id)
        if session:
            await sio.emit('participant_joined', {
                'session_id': session_id,
                'user_id': user_id,
                'username': username,
                'role': role,
                'is_observer': is_observer,
                'participants': [
                    {
                        'user_id': p.user_id,
                        'username': p.username,
                        'role': p.role,
                        'is_observer': p.is_observer
                    }
                    for p in session.participants
                ]
            }, room=session_id)

@sio.event
async def webrtc_offer(sid, data):
    """Forward WebRTC offer"""
    session_id = data.get('session_id')
    offer = data.get('offer')
    from_user = data.get('from_user')
    
    await sio.emit('webrtc_offer', {
        'from_user': from_user,
        'offer': offer
    }, room=session_id, skip_sid=sid)

@sio.event
async def webrtc_answer(sid, data):
    """Forward WebRTC answer"""
    session_id = data.get('session_id')
    answer = data.get('answer')
    from_user = data.get('from_user')
    
    await sio.emit('webrtc_answer', {
        'from_user': from_user,
        'answer': answer
    }, room=session_id, skip_sid=sid)

@sio.event
async def webrtc_ice_candidate(sid, data):
    """Forward ICE candidate"""
    session_id = data.get('session_id')
    candidate = data.get('candidate')
    from_user = data.get('from_user')
    
    await sio.emit('webrtc_ice_candidate', {
        'from_user': from_user,
        'candidate': candidate
    }, room=session_id, skip_sid=sid)



# Pipeline stage to application status mapping
STATUS_TO_PIPELINE_STAGE = {
    "submitted": "scouting",
    "under_review": "scouting",
    "interested": "scouting",
    "rejected": "rejected",
}

APPLICATION_STATUS_LABELS = {
    "submitted": "Application Submitted",
    "under_review": "Under Review",
    "interested": "Selected for Evaluation",
    "rejected": "Not Selected",
}

PIPELINE_STAGE_TO_STATUS = {
    "scouting": "under_review",
    "video_analysis": "under_review",
    "interview": "under_review",
    "trial_scheduled": "under_review",
    "contract_discussion": "under_review",
    "offer_sent": "interested",
    "signed": "interested",
    "rejected": "rejected",
}

PIPELINE_STAGE_PLAYER_LABELS = {
    "scouting": "Under Evaluation",
    "video_analysis": "Video Analysis",
    "interview": "Interview Scheduled",
    "trial_scheduled": "Trial Scheduled",
    "contract_discussion": "Contract Discussion",
    "offer_sent": "Offer Received",
    "signed": "Signed",
    "rejected": "Not Selected",
}

PIPELINE_STAGE_TO_PLAYER_STATUS_OLD = {
    "new": "Application Received",
    "under_review": "Profile Under Review",
    "interview": "Trial or Interview Scheduled",
    "trial": "Trial or Interview Scheduled",
    "shortlisted": "Shortlisted",
    "offer_sent": "Offer Received",
    "rejected": "Application Unsuccessful",
    "signed": "Successfully Signed",
}


def calculate_profile_completion(player: dict) -> dict:
    """Calculate profile completion score and status"""
    fields = {
        # Identity (20%)
        "date_of_birth": 5,
        "nationality": 5,
        "profile_picture": 10,
        # Football info (20%)
        "position": 10,
        "preferred_foot": 5,
        "playing_level": 5,
        # Physical (10%)
        "height": 5,
        "weight": 5,
        # Current situation (15%)
        "current_club": 5,
        "current_country": 5,
        "residence_country": 5,
        # Media (20%)
        "highlight_video": 20,
        # Availability (15%)
        "contract_status": 5,
        "looking_for": 5,
        "bio": 5,
    }
    
    score = 0
    completed = []
    missing = []
    
    for field, weight in fields.items():
        val = player.get(field)
        if val and str(val).strip():
            score += weight
            completed.append(field)
        else:
            missing.append(field)
    
    score = min(score, 100)
    
    # Determine status
    required_for_visibility = ["profile_picture", "nationality", "position", "playing_level", "highlight_video"]
    is_visible = all(player.get(f) for f in required_for_visibility)
    
    if score == 0:
        status = "draft"
    elif not is_visible:
        status = "incomplete"
    else:
        status = "active"
    
    # Quality level
    if score >= 95:
        quality = "Elite"
    elif score >= 90:
        quality = "Gold"
    elif score >= 75:
        quality = "Silver"
    elif score >= 50:
        quality = "Bronze"
    else:
        quality = None
    
    return {
        "completion_score": score,
        "status": status,
        "quality_level": quality,
        "is_visible": is_visible,
        "missing_fields": missing,
        "completed_fields": completed
    }



LEAGUE_CATEGORY_MAP = {
    # Professional leagues
    "Premier League": "Professional",
    "La Liga": "Professional",
    "Bundesliga": "Professional",
    "Serie A": "Professional",
    "Ligue 1": "Professional",
    "Eredivisie": "Professional",
    "Primeira Liga": "Professional",
    "Pro League": "Professional",
    "Saudi Pro League": "Professional",
    "J1 League": "Professional",
    "MLS": "Professional",
    "Brasileirao": "Professional",
    "Primera Division": "Professional",
    "Colombian Primera": "Professional",
    "Egyptian Premier": "Professional",
    "South African PSL": "Professional",
    "CPL": "Professional",
    "Liga MX": "Professional",
    # Semi-Professional
    "Championship": "Semi-Professional",
    "League One": "Semi-Professional",
    "League Two": "Semi-Professional",
    "USL Championship": "Semi-Professional",
    "USL League One": "Semi-Professional",
    "National League": "Semi-Professional",
    "Challenger Pro League": "Semi-Professional",
    "Botola Pro": "Semi-Professional",
    "National": "Semi-Professional",
    "National 2": "Semi-Professional",
    "Ligue 2": "Semi-Professional",
    "Ligue 1 Quebec": "Semi-Professional",
    "Ligue 1 Québec": "Semi-Professional",
    "PLSQ": "Semi-Professional",
    "LSEQ": "Semi-Professional",
    "RSEQ": "Semi-Professional",
    # College/University
    "NCAA Division I": "College",
    "NCAA Division II": "College",
    "NCAA Division III": "College",
    "NAIA": "College",
    "NJCAA": "College",
    "U SPORTS": "College",
    "CCAA": "College",
    # Amateur
    "Semi-Professional": "Semi-Professional",
    "Amateur": "Amateur",
    "National League": "Amateur",
}

def get_org_category(playing_level: str, league_level: str = "") -> str:
    # Check league level first
    if league_level and league_level in LEAGUE_CATEGORY_MAP:
        return LEAGUE_CATEGORY_MAP[league_level]
    # Fall back to playing level
    level_map = {
        "Professional": "Professional",
        "Semi-Professional": "Semi-Professional", 
        "Amateur": "Amateur",
        "University/College": "College",
    }
    return level_map.get(playing_level, playing_level or "Club")

async def anonymize_opportunities(opportunities: list, db) -> list:
    result = []
    for opp in opportunities:
        if opp.get("visibility", "anonymous") != "public":
            org_id = opp.get("club_id")
            club_profile = await db.clubs.find_one({"user_id": org_id}, {"_id": 0}) if org_id else None
            college_profile = await db.colleges.find_one({"user_id": org_id}, {"_id": 0}) if (org_id and not club_profile) else None
            country = opp.get("club_country", "")
            if college_profile:
                anon_label = "Club"
            elif club_profile:
                level = club_profile.get("playing_level", "") or club_profile.get("league_level", "")
                league_level = opp.get("league_level", "")
                # Use opportunity league level to determine category
                category = LEAGUE_CATEGORY_MAP.get(league_level, "")
                if not category and club_profile:
                    category = get_org_category(club_profile.get("playing_level", ""), league_level)
                if category == "College":
                    level_label = "College"
                elif category:
                    level_label = f"{category} Club"
                else:
                    level_label = "Club"
                anon_label = level_label
            else:
                anon_label = "Club"
            opp["club_name"] = anon_label
            opp["club_id"] = "anonymous"
        result.append(opp)
    return result

# ============ AGENT REPRESENTATION ENDPOINTS ============

@api_router.get("/player/agent-representation")
async def get_agent_representation(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403, detail="Player only")
    data = await db.agent_representation.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    return data or {"user_id": current_user["user_id"], "representation_status": None}

@api_router.put("/player/agent-representation")
async def update_agent_representation(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403, detail="Player only")
    AGENT_REP_EDITABLE_FIELDS = {
        "representation_status", "agent_id", "agent_name", "agency_name",
        "mandate_status", "mandate_start_date", "mandate_end_date",
    }
    safe_data = {k: v for k, v in data.items() if k in AGENT_REP_EDITABLE_FIELDS}
    safe_data["user_id"] = current_user["user_id"]
    safe_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.agent_representation.update_one(
        {"user_id": current_user["user_id"]},
        {"$set": safe_data},
        upsert=True
    )
    # Also update player profile with representation_status
    await db.players.update_one(
        {"user_id": current_user["user_id"]},
        {"$set": {"representation_status": data.get("representation_status"), "mandate_status": data.get("mandate_status")}}
    )
    return {"success": True}

@api_router.get("/players/{player_id}/agent-representation")
async def get_player_agent_representation(player_id: str, current_user: dict = Depends(get_current_user)):
    data = await db.agent_representation.find_one({"user_id": player_id}, {"_id": 0})
    if not data:
        return {"user_id": player_id, "representation_status": None}
    # Privacy: hide agent contact details unless admin or player allows
    if current_user["role"] != "admin" and current_user["user_id"] != player_id:
        if not data.get("allow_contact_sharing", False):
            data.pop("agent_email", None)
            data.pop("agent_phone", None)
            data.pop("agent_name", None)
            data.pop("agency_name", None)
    return data

@api_router.put("/admin/players/{user_id}/agent-representation")
async def admin_update_agent_representation(user_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    data["user_id"] = user_id
    data["admin_updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.agent_representation.update_one(
        {"user_id": user_id},
        {"$set": data},
        upsert=True
    )
    if "representation_status" in data:
        await db.players.update_one(
            {"user_id": user_id},
            {"$set": {"representation_status": data.get("representation_status"), "mandate_status": data.get("mandate_status")}}
        )
    return {"success": True}


@api_router.post("/chat-requests/{request_id}/deletion-request")
async def request_chat_deletion(request_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] == "player":
        raise HTTPException(status_code=403, detail="Not authorized")
    
    # Store deletion request
    deletion_doc = {
        "id": str(uuid.uuid4()),
        "request_id": request_id,
        "requester_id": current_user["user_id"],
        "requester_role": current_user["role"],
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.chat_deletion_requests.insert_one(deletion_doc)
    
    # Notify admin
    await create_notification(
        "admin-001",
        "deletion_request",
        f"Organization requests deletion of chat request {request_id}",
        {"request_id": request_id, "requester_id": current_user["user_id"]}
    )
    
    return {"success": True, "message": "Deletion request sent to admin"}

@api_router.get("/admin/fix-pipeline-stages")
async def fix_pipeline_stages(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    result = await db.pipeline.update_many(
        {"stage": {"$in": ["scouting", "submitted", "viewed", "shortlisted", "interview_requested", "accepted", "rejected_old"]}},
        {"$set": {"stage": "New Application"}}
    )
    return {"fixed": result.modified_count}


@api_router.get("/player/completion")
async def get_profile_completion(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403, detail="Player only")
    player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not player:
        return {"completion_score": 0, "status": "draft", "missing_fields": [], "is_visible": False}
    completion = calculate_profile_completion(player)
    # Update player status in DB
    await db.players.update_one(
        {"user_id": current_user["user_id"]},
        {"$set": {
            "profile_status": completion["status"],
            "completion_score": completion["completion_score"]
        }}
    )
    return completion


@api_router.delete("/admin/clubs/{club_id}")
async def delete_club(club_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    await db.clubs.delete_one({"user_id": club_id})
    await db.users.delete_one({"id": club_id})
    return {"message": "Club deleted"}

@api_router.get("/admin/club-applications")
async def get_club_applications_admin_review(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    # Exclude college-role users so colleges only appear in the college admin section
    college_user_ids = await db.users.distinct("id", {"role": "college"})
    all_clubs = await db.clubs.find({"user_id": {"$nin": college_user_ids}}, {"_id": 0}).to_list(1000)
    return all_clubs

@api_router.put("/admin/club-applications/{club_id}")
async def update_club_application(club_id: str, update: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update.pop("_id", None)
    await db.clubs.update_one({"user_id": club_id}, {"$set": update})
    # Send approval email if approved
    if update.get("approved") and update.get("status") == "approved":
        try:
            club = await db.clubs.find_one({"user_id": club_id}, {"_id": 0})
            if club:
                email = club.get("rep_email") or club.get("email")
                name = club.get("name", "")
                await send_org_approved(email, name, "club")
        except Exception as e:
            print(f"Email error: {e}")
    return {"message": "Updated"}


@api_router.post("/admin/invite-analyst")
async def invite_analyst(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    email = data.get("email")
    name = data.get("name")
    if not email or not name:
        raise HTTPException(status_code=400, detail="Name and email required")
    existing = await db.users.find_one({"email": email})
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    import secrets
    activation_token = secrets.token_urlsafe(32)
    user_id = str(uuid.uuid4())
    user_doc = {
        "id": user_id,
        "email": email,
        "password_hash": "",
        "role": "analyst",
        "status": "invited",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.users.insert_one(user_doc)
    analyst_doc = {
        "user_id": user_id,
        "name": name,
        "email": email,
        "approved": False,
        "certified_analyst": False,
        "status": "invited",
        "activation_token": activation_token,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "country": data.get("country", ""),
        "analyst_type": data.get("analyst_type", ""),
        "experience": data.get("experience", ""),
        "bio": data.get("bio", ""),
        "certifications": data.get("certifications", ""),
        "current_organization": data.get("current_organization", ""),
        "website": data.get("website", ""),
        "linkedin": data.get("linkedin", ""),
        "badges": [],
    }
    await db.analysts.insert_one(analyst_doc)
    frontend_url = os.environ.get("FRONTEND_URL", "https://www.soccermatch.app")
    activation_link = f"{frontend_url}/analyst/activate/{activation_token}"
    # Send invitation email
    try:
        await send_analyst_invitation(email, name, activation_link)
    except Exception as e:
        print(f"Email error: {e}")
    return {"message": "Analyst invited", "activation_link": activation_link, "token": activation_token}

@api_router.post("/analyst/activate/{token}")
async def activate_analyst(token: str, data: dict):
    password = data.get("password")
    if not password or len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")
    analyst = await db.analysts.find_one({"activation_token": token}, {"_id": 0})
    if not analyst:
        raise HTTPException(status_code=404, detail="Invalid or expired activation link")
    if analyst.get("status") == "active":
        raise HTTPException(status_code=400, detail="Account already activated")
    hashed = hash_password(password)
    await db.users.update_one({"id": analyst["user_id"]}, {"$set": {"password_hash": hashed, "status": "active"}})
    await db.analysts.update_one(
        {"activation_token": token},
        {"$set": {
            "status": "active",
            "approved": True,
            "certified_analyst": True,
            "activated_at": datetime.now(timezone.utc).isoformat(),
            "badges": ["soccer_match_certified_analyst"],
            "activation_token": None
        }}
    )
    login_token = create_token(analyst["user_id"], analyst["email"], "analyst")
    return AuthResponse(token=login_token, role="analyst", user_id=analyst["user_id"], email=analyst["email"])


@api_router.get("/my-permissions")
async def get_my_permissions(current_user: dict = Depends(get_current_user)):
    role = current_user["role"]
    user_id = current_user["user_id"]
    
    # Get user data based on role
    user_data = {}
    if role == "player":
        player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
        user_data = player or {}
    elif role in ["club"]:
        club = await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
        user_data = club or {}
    elif role == "college_agency":
        agency = await db.college_agencies.find_one({"user_id": user_id}, {"_id": 0})
        user_data = agency or {}
    elif role == "college":
        college = await db.colleges.find_one({"user_id": user_id}, {"_id": 0})
        if not college:
            college = await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
        user_data = college or {}
    elif role == "federation":
        fed = await db.federations.find_one({"user_id": user_id}, {"_id": 0})
        user_data = fed or {}
    elif role == "agent":
        agent = await db.agents.find_one({"user_id": user_id}, {"_id": 0})
        user_data = agent or {}
    elif role == "specialist":
        spec = await db.specialists.find_one({"user_id": user_id}, {"_id": 0})
        user_data = spec or {}
    elif role == "analyst":
        analyst = await db.analysts.find_one({"user_id": user_id}, {"_id": 0})
        user_data = analyst or {}
    
    # Get subscription
    subscription = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    
    # Check if subscription is active
    from subscription_plans import is_subscription_active, get_plan
    sub_active = subscription and is_subscription_active(subscription)
    
    status = get_user_status(role, user_data)
    
    # Override status if premium subscription active
    if sub_active:
        plan_id = subscription.get("plan_id", "")
        if plan_id == "player_premium":
            status = "premium"
    
    permissions = get_permissions(role, status)
    
    return {
        "role": role,
        "status": status,
        "permissions": permissions,
        "is_premium": user_data.get("is_premium", False),
    }


# ============ SUBSCRIPTION ENDPOINTS ============

@api_router.get("/subscription/plans")
async def get_subscription_plans(current_user: dict = Depends(get_current_user)):
    role = current_user["role"]
    plans = get_plans_for_role(role)
    return {"plans": plans, "role": role}

@api_router.get("/subscription/my")
async def get_my_subscription(current_user: dict = Depends(get_current_user)):
    role = current_user["role"]
    user_id = current_user["user_id"]
    sub = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    if not sub:
        default = get_default_plan(role)
        return {
            "plan_id": default,
            "plan": get_plan(default) if default else None,
            "status": "none",
            "is_active": False,
        }
    plan = get_plan(sub.get("plan_id", ""))
    return {
        **sub,
        "plan": plan,
        "is_active": is_subscription_active(sub),
    }

@api_router.post("/subscription/assign")
async def assign_subscription(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    
    target_user_id = data.get("user_id")
    plan_id = data.get("plan_id")
    billing = data.get("billing", "yearly")
    
    if not target_user_id or not plan_id:
        raise HTTPException(status_code=400, detail="user_id and plan_id required")
    
    plan = get_plan(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    
    sub = create_subscription(plan_id, billing)
    sub["user_id"] = target_user_id
    sub["assigned_by"] = current_user["user_id"]
    sub["assigned_at"] = datetime.now(timezone.utc).isoformat()
    
    await db.subscriptions.update_one(
        {"user_id": target_user_id},
        {"$set": sub},
        upsert=True
    )
    
    # Update player premium status
    if plan.get("role") == "player" and plan_id == "player_premium":
        await db.players.update_one(
            {"user_id": target_user_id},
            {"$set": {"is_premium": True}}
        )
    
    return {"message": "Subscription assigned", "subscription": sub}

@api_router.post("/subscription/cancel")
async def cancel_subscription(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin only")
    
    target_user_id = data.get("user_id")
    await db.subscriptions.update_one(
        {"user_id": target_user_id},
        {"$set": {"status": "cancelled", "cancelled_at": datetime.now(timezone.utc).isoformat()}}
    )
    # Also reset is_premium on player document
    await db.players.update_one(
        {"user_id": target_user_id},
        {"$set": {"is_premium": False, "premium_status": "cancelled"}}
    )
    return {"message": "Subscription cancelled"}

@api_router.get("/admin/subscriptions")
async def get_all_subscriptions(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    subs = await db.subscriptions.find({}, {"_id": 0}).to_list(1000)
    
    # Enrich with user names
    for sub in subs:
        uid = sub.get("user_id")
        if uid:
            player = await db.players.find_one({"user_id": uid}, {"_id": 0, "name": 1, "email": 1})
            if player:
                sub["user_name"] = player.get("name", "")
                sub["user_email"] = player.get("email", "")
                sub["user_role"] = "player"
            else:
                for collection, role in [("clubs", "club"), ("agents", "agent"), ("specialists", "specialist"), ("federations", "federation"), ("colleges", "college")]:
                    org = await db[collection].find_one({"user_id": uid}, {"_id": 0, "name": 1, "email": 1})
                    if org:
                        sub["user_name"] = org.get("name", "")
                        sub["user_email"] = org.get("email", "")
                        sub["user_role"] = role
                        break
    
    return subs


@api_router.get("/admin/applications")
async def get_all_applications_admin(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    applications = await db.applications.find({}, {"_id": 0}).sort("created_at", -1).to_list(2000)
    
    # Enrich with player and opportunity names
    for app in applications:
        player = await db.players.find_one({"user_id": app.get("player_id")}, {"_id": 0, "name": 1})
        if player:
            app["player_name"] = player.get("name", "Unknown")
        opp = await db.opportunities.find_one({"id": app.get("opportunity_id")}, {"_id": 0, "position": 1, "club_name": 1, "country": 1})
        if opp:
            app["opportunity_title"] = f"{opp.get('position', '')} - {opp.get('club_name', '')} ({opp.get('country', '')})"
    
    return applications

@api_router.get("/admin/opportunities")
async def admin_get_opportunities(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    opps = await db.opportunities.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return opps

@api_router.put("/admin/opportunities/{opp_id}")
async def admin_update_opportunity(opp_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    data.pop("_id", None)
    await db.opportunities.update_one({"id": opp_id}, {"$set": data})
    return {"message": "Updated"}

@api_router.post("/admin/opportunities/{opp_id}/approve")
async def admin_approve_opportunity(opp_id: str, data: dict, background_tasks: BackgroundTasks, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)

    opp = await db.opportunities.find_one({"id": opp_id}, {"_id": 0})
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")

    tier = data.get("tier", "amateur")
    credit_cost = get_tier_cost(tier)
    await db.opportunities.update_one(
        {"id": opp_id},
        {"$set": {
            "status": "published",
            "admin_status": "approved",
            "tier": tier,
            "credit_cost": credit_cost,
            "approved_at": datetime.now(timezone.utc).isoformat(),
            "approved_by": current_user["user_id"],
        }}
    )

    # Email notification to the org
    try:
        org_email = await get_user_email(opp["club_id"])
        if org_email:
            background_tasks.add_task(
                send_opportunity_published,
                org_email,
                opp.get("club_name", ""),
                opp.get("position") or (opp.get("positions") or [""])[0],
                opp.get("league_level", "")
            )
    except Exception as e:
        logger.error(f"Failed to schedule opportunity published email: {e}")

    # Notify matching players (email + in-app) based on their looking_for field
    # Email is rate-limited to 1 per player per day to avoid spam
    try:
        opp_level = opp.get("league_level", "")
        opp_position = opp.get("position") or (opp.get("positions") or [""])[0]
        org_name = opp.get("club_name", "")
        level_map = {
            "College / University": "University Opportunities",
            "Semi-Professional": "Semi-Professional Opportunities",
            "Professional": "Professional Opportunities",
            "Amateur": "Amateur Opportunities",
            "National Team": "Professional Opportunities",
        }
        looking_for_label = next(
            (label for prefix, label in level_map.items() if opp_level.startswith(prefix)),
            None
        )
        if looking_for_label:
            matched_players = await db.players.find(
                {"approved": True, "looking_for": {"$in": [looking_for_label, "All"]}},
                {"_id": 0, "user_id": 1, "name": 1, "email": 1}
            ).to_list(length=None)
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            for player in matched_players:
                # In-app notification always sent
                if player.get("user_id"):
                    await create_notification(
                        player["user_id"],
                        "opportunity_match",
                        f"New {looking_for_label.replace(' Opportunities', '')} opportunity: {opp_position} at {org_name}",
                        {"opportunity_id": opp_id, "league_level": opp_level, "position": opp_position, "org_name": org_name}
                    )
                # Email: max 1 per player per day
                if player.get("email") and player.get("name") and player.get("user_id"):
                    throttle_key = f"opp_match:{player['user_id']}:{today_str}"
                    already_sent = await db.email_throttle.find_one({"key": throttle_key})
                    if not already_sent:
                        await db.email_throttle.insert_one({"key": throttle_key, "created_at": datetime.now(timezone.utc).isoformat()})
                        background_tasks.add_task(
                            send_new_opportunity_match,
                            player["email"],
                            player["name"],
                            opp_position,
                            opp_level,
                            org_name,
                            opp_id
                        )
    except Exception as e:
        logger.error(f"Failed to schedule opportunity match notifications: {e}")

    return {"message": "Opportunity approved and published"}

@api_router.post("/admin/opportunities/{opp_id}/reject")
async def admin_reject_opportunity(opp_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    await db.opportunities.update_one(
        {"id": opp_id},
        {"$set": {
            "status": "rejected",
            "admin_status": "rejected",
            "public_feedback": data.get("feedback", ""),
            "admin_notes": data.get("notes", ""),
        }}
    )
    return {"message": "Opportunity rejected"}

@api_router.post("/admin/opportunities/{opp_id}/request-changes")
async def admin_request_changes(opp_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    await db.opportunities.update_one(
        {"id": opp_id},
        {"$set": {
            "status": "changes_requested",
            "admin_status": "changes_requested",
            "public_feedback": data.get("feedback", ""),
            "admin_notes": data.get("notes", ""),
        }}
    )
    return {"message": "Changes requested"}


@api_router.post("/admin/migrate-opportunities")
async def migrate_opportunities(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    result = await db.opportunities.update_many(
        {},  # Match ALL opportunities
        {"$set": {"status": "pending_review", "admin_status": "pending_review", "credit_cost": None}}
    )
    return {"migrated": result.modified_count}


# ============ CREDIT SYSTEM ============

async def get_player_credits(user_id: str) -> int:
    player = await db.players.find_one({"user_id": user_id}, {"_id": 0, "credits": 1})
    return player.get("credits", 0) if player else 0

async def get_academy_credits(user_id: str) -> int:
    academy = await db.academies.find_one({"user_id": user_id}, {"_id": 0, "credits": 1})
    return academy.get("credits", 0) if academy else 0

async def add_academy_credits(user_id: str, amount: int, transaction_type: str, reason: str, reference: str = None):
    await db.academies.update_one({"user_id": user_id}, {"$inc": {"credits": amount}})
    transaction = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "user_type": "academy",
        "type": transaction_type,
        "amount": amount,
        "reason": reason,
        "reference": reference,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.credit_transactions.insert_one(transaction)
    return transaction

async def deduct_academy_credits(user_id: str, amount: int, transaction_type: str, reason: str, reference: str = None):
    academy = await db.academies.find_one({"user_id": user_id}, {"_id": 0, "credits": 1})
    balance = academy.get("credits", 0) if academy else 0
    if balance < amount:
        return False
    await db.academies.update_one({"user_id": user_id}, {"$inc": {"credits": -amount}})
    transaction = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "user_type": "academy",
        "type": transaction_type,
        "amount": -amount,
        "reason": reason,
        "reference": reference,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.credit_transactions.insert_one(transaction)
    return True

async def add_credits(user_id: str, amount: int, transaction_type: str, reason: str, reference: str = None):
    # Update player balance
    await db.players.update_one(
        {"user_id": user_id},
        {"$inc": {"credits": amount}}
    )
    # Record transaction
    transaction = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "type": transaction_type,
        "amount": amount,
        "reason": reason,
        "reference": reference,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.credit_transactions.insert_one(transaction)
    return transaction

async def deduct_credits(user_id: str, amount: int, transaction_type: str, reason: str, reference: str = None):
    player = await db.players.find_one({"user_id": user_id}, {"_id": 0, "credits": 1})
    balance = player.get("credits", 0) if player else 0
    if balance < amount:
        return False
    await db.players.update_one(
        {"user_id": user_id},
        {"$inc": {"credits": -amount}}
    )
    transaction = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "type": transaction_type,
        "amount": -amount,
        "reason": reason,
        "reference": reference,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.credit_transactions.insert_one(transaction)
    return True

async def grant_reward(user_id: str, reward_type: str) -> bool:
    # Check if already granted
    existing = await db.credit_transactions.find_one({
        "user_id": user_id,
        "type": reward_type
    })
    if existing:
        return False
    
    # Check free credit cap
    player = await db.players.find_one({"user_id": user_id}, {"_id": 0, "credits": 1})
    balance = player.get("credits", 0) if player else 0
    
    amount = REWARD_TYPES.get(reward_type, 0)
    if amount == 0:
        return False
    
    await add_credits(user_id, amount, reward_type, f"Reward: {reward_type.replace('_', ' ')}")
    return True

@api_router.get("/player/credits")
async def get_credits(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    user_id = current_user["user_id"]
    balance = await get_player_credits(user_id)
    transactions = await db.credit_transactions.find(
        {"user_id": user_id}, {"_id": 0}
    ).sort("created_at", -1).to_list(50)
    return {"balance": balance, "transactions": transactions}

@api_router.post("/player/credits/claim-reward")
async def claim_reward(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    reward_type = data.get("reward_type")
    if reward_type not in REWARD_TYPES:
        raise HTTPException(status_code=400, detail="Invalid reward type")
    
    user_id = current_user["user_id"]
    player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    
    if not player:
        raise HTTPException(status_code=404, detail="Player profile not found")
    
    # Verify eligibility based on reward type
    if reward_type == "email_verification":
        if not user or not user.get("email_verified"):
            raise HTTPException(status_code=400, detail="Email not verified yet. Please verify your email first.")
    
    elif reward_type == "profile_completion":
        required = ["profile_picture", "first_name", "last_name", "date_of_birth", 
                    "residence_country", "citizenship", "position", "height", 
                    "weight", "strong_foot", "target_level", "highlight_video"]
        missing = [f for f in required if not player.get(f)]
        if missing:
            raise HTTPException(status_code=400, detail=f"Profile incomplete. Missing: {', '.join(missing)}")
    
    elif reward_type == "highlights_uploaded":
        has_highlight = player.get("highlight_video") or player.get("youtube_link") or player.get("vimeo_link")
        if not has_highlight:
            raise HTTPException(status_code=400, detail="No highlight video found. Please upload a highlight video first.")
    
    elif reward_type == "referral_reward":
        # Check if player has a verified referral
        referral = await db.referrals.find_one({"referrer_id": user_id, "verified": True})
        if not referral:
            raise HTTPException(status_code=400, detail="No verified referral found yet.")
    
    granted = await grant_reward(user_id, reward_type)
    if not granted:
        raise HTTPException(status_code=400, detail="Reward already claimed")
    return {"message": "Reward granted", "amount": REWARD_TYPES[reward_type]}

@api_router.get("/player/credits/packs")
async def get_credit_packs(current_user: dict = Depends(get_current_user)):
    return CREDIT_PACKS

@api_router.get("/player/credits/transactions")
async def get_credit_transactions(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    transactions = await db.credit_transactions.find(
        {"user_id": current_user["user_id"]}, {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    return transactions

@api_router.get("/admin/player-credits/{user_id}")
async def admin_get_player_credits(user_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    balance = await get_player_credits(user_id)
    transactions = await db.credit_transactions.find(
        {"user_id": user_id}, {"_id": 0}
    ).sort("created_at", -1).to_list(100)
    return {"balance": balance, "transactions": transactions}

@api_router.post("/admin/credits/adjust")
async def admin_adjust_credits(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    user_id = data.get("user_id")
    amount = data.get("amount", 0)
    note = data.get("note", "")
    user_type = data.get("user_type", "player")
    if not note:
        raise HTTPException(status_code=400, detail="Internal note required")
    if user_type == "academy":
        if amount > 0:
            await add_academy_credits(user_id, amount, "admin_adjustment", f"Admin adjustment: {note}")
        else:
            await deduct_academy_credits(user_id, abs(amount), "admin_adjustment", f"Admin adjustment: {note}")
    else:
        if amount > 0:
            await add_credits(user_id, amount, "admin_adjustment", f"Admin adjustment: {note}")
        else:
            await deduct_credits(user_id, abs(amount), "admin_adjustment", f"Admin adjustment: {note}")
    return {"message": "Credits adjusted"}

@api_router.post("/admin/credits/refund/{application_id}")
async def admin_refund_credits(application_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    app = await db.applications.find_one({"id": application_id}, {"_id": 0})
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.get("credits_refunded"):
        raise HTTPException(status_code=400, detail="Already refunded")
    credit_cost = app.get("credit_cost", 0)
    if credit_cost > 0:
        await add_credits(app["player_id"], credit_cost, "refund", f"Refund for application {application_id}")
        await db.applications.update_one(
            {"id": application_id},
            {"$set": {"credits_refunded": True}}
        )
    return {"message": f"Refunded {credit_cost} credits"}

@api_router.get("/admin/credit-purchases")
async def admin_get_credit_purchases(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    transactions = await db.credit_transactions.find(
        {"type": "credit_purchase"}, {"_id": 0}
    ).sort("created_at", -1).to_list(500)
    # Enrich with player names
    user_ids = list({tx["user_id"] for tx in transactions if tx.get("user_id")})
    users = await db.users.find({"id": {"$in": user_ids}}, {"_id": 0, "id": 1, "name": 1, "email": 1}).to_list(1000)
    user_map = {u["id"]: u for u in users}
    for tx in transactions:
        u = user_map.get(tx.get("user_id"), {})
        tx["player_name"] = u.get("name", "Unknown")
        tx["player_email"] = u.get("email", "")
    return {"purchases": transactions}


# ============ AI ENDPOINTS ============

@api_router.post("/ai/recruitment-chat")
async def ai_recruitment_chat(data: dict, current_user: dict = Depends(get_current_user)):
    import traceback
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    messages = data.get("messages", [])
    if not messages:
        raise HTTPException(status_code=400, detail="No messages provided")
    try:
        player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
        response = await get_recruitment_chat_response(messages, player)
    except Exception as e:
        tb = traceback.format_exc()
        logger.error(f"AI chat error: {e}\n{tb}")
        raise HTTPException(status_code=500, detail=f"AI service error: {type(e).__name__}: {e}")
    return {"response": response}

@api_router.post("/ai/player-search")
async def ai_player_search(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ("club", "college", "college_agency", "agent", "specialist", "admin"):
        raise HTTPException(status_code=403)
    query = data.get("query", "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Query required")
    try:
        filters = await parse_player_search_query(query)
    except Exception as e:
        logger.error(f"AI player search error: {e}")
        raise HTTPException(status_code=500, detail=f"AI service error: {e}")
    return {"filters": filters}


# ============ STRIPE ENDPOINTS ============

CREDIT_PACKS_STRIPE = {
    "starter": {"credits": 10, "price": 499, "name": "Starter Pack - 10 Credits"},
    "standard": {"credits": 25, "price": 999, "name": "Standard Pack - 25 Credits"},
    "pro": {"credits": 75, "price": 2499, "name": "Pro Pack - 75 Credits"},
    "elite": {"credits": 200, "price": 5999, "name": "Elite Pack - 200 Credits"},
}

@api_router.post("/stripe/create-academy-checkout")
@limiter.limit("20/minute")
async def create_academy_checkout_session(request: Request, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "academy":
        raise HTTPException(status_code=403, detail="Academies only")
    pack_id = data.get("pack_id")
    pack = CREDIT_PACKS_STRIPE.get(pack_id)
    if not pack:
        raise HTTPException(status_code=400, detail="Invalid pack")
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": "usd",
                    "product_data": {"name": pack["name"]},
                    "unit_amount": pack["price"],
                },
                "quantity": 1,
            }],
            mode="payment",
            success_url="https://www.soccermatch.app/academy/credits?success=true",
            cancel_url="https://www.soccermatch.app/academy/credits?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "user_type": "academy",
                "pack_id": pack_id,
                "credits": str(pack["credits"]),
            }
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@api_router.post("/stripe/create-checkout")
@limiter.limit("20/minute")
async def create_checkout_session(request: Request, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403, detail="Players only")
    
    pack_id = data.get("pack_id")
    pack = CREDIT_PACKS_STRIPE.get(pack_id)
    if not pack:
        raise HTTPException(status_code=400, detail="Invalid pack")
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{
                "price_data": {
                    "currency": "usd",
                    "product_data": {"name": pack["name"]},
                    "unit_amount": pack["price"],
                },
                "quantity": 1,
            }],
            mode="payment",
            success_url="https://www.soccermatch.app/player/credits?success=true",
            cancel_url="https://www.soccermatch.app/player/credits?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "pack_id": pack_id,
                "credits": str(pack["credits"]),
            }
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@api_router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
    
    try:
        event = stripe.Webhook.construct_event(payload, sig_header, webhook_secret)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    
    if event["type"] == "customer.subscription.created" or event["type"] == "customer.subscription.updated":
        sub = event["data"]["object"]
        user_id = sub.get("metadata", {}).get("user_id")
        sub_type = sub.get("metadata", {}).get("type")
        
        if not user_id:
            customer_id = sub.get("customer")
            player = await db.players.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
            if player:
                user_id = player["user_id"]
                sub_type = "premium_subscription"
            else:
                club = await db.clubs.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
                if club:
                    user_id = club["user_id"]
                    sub_type = "club_subscription"
                else:
                    agent = await db.agents.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
                    if agent:
                        user_id = agent["user_id"]
                        sub_type = "agent_subscription"
                    else:
                        college = await db.colleges.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
                        if college:
                            user_id = college["user_id"]
                            sub_type = "college_subscription"
                        else:
                            specialist = await db.specialists.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
                            if specialist:
                                user_id = specialist["user_id"]
                                sub_type = "specialist_subscription"
        
        if user_id and sub_type == "club_subscription":
            status = sub.get("status")
            period_end = sub.get("current_period_end")
            plan_id = sub.get("metadata", {}).get("plan_id")
            if not plan_id:
                club = await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
                plan_id = club.get("active_plan") if club else None
            if status == "active" and plan_id:
                await activate_club_subscription(user_id, plan_id, sub["id"], period_end)
            elif status in ["canceled", "unpaid", "past_due"]:
                await db.clubs.update_one(
                    {"user_id": user_id},
                    {"$set": {"club_sub_status": status if status != "canceled" else "cancelled"}}
                )
                await db.subscriptions.update_one(
                    {"user_id": user_id},
                    {"$set": {"status": status}}
                )
        elif user_id and sub_type == "agent_subscription":
            status = sub.get("status")
            period_end = sub.get("current_period_end")
            if status == "active":
                await activate_agent_subscription(user_id, sub["id"], period_end)
            elif status in ["canceled", "unpaid", "past_due"]:
                await db.agents.update_one(
                    {"user_id": user_id},
                    {"$set": {"agent_sub_status": status if status != "canceled" else "cancelled"}}
                )
                await db.subscriptions.update_one(
                    {"user_id": user_id},
                    {"$set": {"status": status}}
                )
        elif user_id and sub_type == "college_subscription":
            status = sub.get("status")
            period_end = sub.get("current_period_end")
            if status == "active":
                await activate_college_subscription(user_id, sub["id"], period_end)
            elif status in ["canceled", "unpaid", "past_due"]:
                is_college = await db.colleges.find_one({"user_id": user_id}, {"_id": 0})
                target = db.colleges if is_college else db.clubs
                await target.update_one(
                    {"user_id": user_id},
                    {"$set": {"college_sub_status": status if status != "canceled" else "cancelled"}}
                )
                await db.subscriptions.update_one(
                    {"user_id": user_id},
                    {"$set": {"status": status}}
                )
        elif user_id and sub_type == "specialist_subscription":
            status = sub.get("status")
            period_end = sub.get("current_period_end")
            if status == "active":
                await activate_specialist_subscription(user_id, sub["id"], period_end)
            elif status in ["canceled", "unpaid", "past_due"]:
                await db.specialists.update_one(
                    {"user_id": user_id},
                    {"$set": {"specialist_sub_status": status if status != "canceled" else "cancelled"}}
                )
                await db.subscriptions.update_one(
                    {"user_id": user_id},
                    {"$set": {"status": status}}
                )
        elif user_id:
            status = sub.get("status")
            period_end = sub.get("current_period_end")
            if status == "active":
                await activate_premium(user_id, sub["id"], period_end)
            elif status in ["canceled", "unpaid", "past_due"]:
                await db.players.update_one(
                    {"user_id": user_id},
                    {"$set": {"is_premium": False, "premium_status": status}}
                )
                await db.subscriptions.update_one(
                    {"user_id": user_id},
                    {"$set": {"status": status}}
                )
    
    elif event["type"] == "customer.subscription.deleted":
        sub = event["data"]["object"]
        customer_id = sub.get("customer")
        player = await db.players.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
        if player:
            await db.players.update_one(
                {"user_id": player["user_id"]},
                {"$set": {"is_premium": False, "premium_status": "cancelled"}}
            )
            await db.subscriptions.update_one(
                {"user_id": player["user_id"]},
                {"$set": {"status": "cancelled"}}
            )
    
    elif event["type"] == "invoice.payment_succeeded":
        invoice = event["data"]["object"]
        sub_id = invoice.get("subscription")
        customer_id = invoice.get("customer")
        if sub_id:
            player = await db.players.find_one({"stripe_subscription_id": sub_id}, {"_id": 0})
            if not player:
                player = await db.players.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
            if player:
                await grant_premium_credits(player["user_id"], sub_id)
    
    elif event["type"] == "invoice.payment_failed":
        invoice = event["data"]["object"]
        sub_id = invoice.get("subscription")
        if sub_id:
            player = await db.players.find_one({"stripe_subscription_id": sub_id}, {"_id": 0})
            if player:
                await db.players.update_one(
                    {"user_id": player["user_id"]},
                    {"$set": {"premium_status": "past_due"}}
                )
    
    elif event["type"] == "checkout.session.completed":
        session = event["data"]["object"]
        metadata = session.get("metadata", {})
        user_id = metadata.get("user_id")
        session_type = metadata.get("type", "credit_purchase")
        session_id = session.get("id")
        
        if session_type == "premium_subscription":
            sub_id = session.get("subscription")
            if user_id and sub_id:
                period_end = None
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    period_end = sub.get("current_period_end")
                    await activate_premium(user_id, sub_id, period_end)
                    await grant_premium_credits(user_id, sub_id)
                except Exception as e:
                    print(f"Premium activation error: {e}")
        
        elif session_type == "club_subscription":
            sub_id = session.get("subscription")
            plan_id = metadata.get("plan_id")
            if user_id and sub_id and plan_id:
                period_end = None
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    period_end = sub.get("current_period_end")
                    await activate_club_subscription(user_id, plan_id, sub_id, period_end)
                    club = await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
                    if club:
                        email = club.get("rep_email") or club.get("email")
                        if email:
                            await send_org_approved(email, club.get("name", ""), "club")
                except Exception as e:
                    print(f"Club subscription activation error: {e}")
        
        elif session_type == "agent_subscription":
            sub_id = session.get("subscription")
            if user_id and sub_id:
                period_end = None
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    period_end = sub.get("current_period_end")
                    await activate_agent_subscription(user_id, sub_id, period_end)
                    agent = await db.agents.find_one({"user_id": user_id}, {"_id": 0})
                    if agent and agent.get("email"):
                        await send_org_approved(agent["email"], agent.get("name", ""), "agent")
                except Exception as e:
                    print(f"Agent subscription activation error: {e}")
        
        elif session_type == "college_subscription":
            sub_id = session.get("subscription")
            if user_id and sub_id:
                period_end = None
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    period_end = sub.get("current_period_end")
                    await activate_college_subscription(user_id, sub_id, period_end)
                    college = await db.colleges.find_one({"user_id": user_id}, {"_id": 0}) or await db.clubs.find_one({"user_id": user_id}, {"_id": 0})
                    if college:
                        email = college.get("rep_email") or college.get("email")
                        if email:
                            await send_org_approved(email, college.get("name", ""), "college")
                except Exception as e:
                    print(f"College subscription activation error: {e}")
        
        elif session_type == "specialist_subscription":
            sub_id = session.get("subscription")
            if user_id and sub_id:
                period_end = None
                try:
                    sub = stripe.Subscription.retrieve(sub_id)
                    period_end = sub.get("current_period_end")
                    await activate_specialist_subscription(user_id, sub_id, period_end)
                    specialist = await db.specialists.find_one({"user_id": user_id}, {"_id": 0})
                    if specialist and specialist.get("email"):
                        await send_org_approved(specialist["email"], specialist.get("name", ""), "specialist")
                except Exception as e:
                    print(f"Specialist subscription activation error: {e}")
        else:
            pack_id = metadata.get("pack_id")
            credits = int(metadata.get("credits", 0))
            user_type = metadata.get("user_type", "player")

            # Idempotency check
            existing = await db.credit_transactions.find_one({"reference": session_id})
            if existing:
                return {"status": "already processed"}

            if user_id and credits > 0:
                if user_type == "academy":
                    await add_academy_credits(
                        user_id,
                        credits,
                        "credit_purchase",
                        f"Purchase: {pack_id} pack ({credits} credits)",
                        session_id
                    )
                else:
                    await add_credits(
                        user_id,
                        credits,
                        "credit_purchase",
                        f"Purchase: {pack_id} pack ({credits} credits)",
                        session_id
                    )
                try:
                    player = await db.players.find_one({"user_id": user_id}, {"_id": 0})
                    user = await db.users.find_one({"id": user_id}, {"_id": 0})
                    if user and player:
                        pack_info = CREDIT_PACKS_STRIPE.get(pack_id, {})
                        amount = f"${pack_info.get('price', 0)/100:.2f}"
                        await send_credit_purchase_confirmation(
                            user["email"],
                            player.get("name", "Player"),
                            credits,
                            pack_info.get("name", pack_id),
                            amount
                        )
                except Exception as e:
                    print(f"Email error: {e}")
    
    return {"status": "ok"}


@api_router.get("/verify-email/{token}")
async def verify_email(token: str):
    user = await db.users.find_one({"email_verification_token": token}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="Invalid or expired verification link")
    await db.users.update_one(
        {"id": user["id"]},
        {"$set": {"email_verified": True, "email_verification_token": None}}
    )
    try:
        await grant_reward(user["id"], "email_verification")
    except:
        pass
    
    # Check for pending referral and grant reward to referrer
    try:
        referral = await db.referrals.find_one({"referred_id": user["id"], "verified": False})
        if referral:
            await db.referrals.update_one(
                {"referred_id": user["id"]},
                {"$set": {"verified": True, "verified_at": datetime.now(timezone.utc).isoformat()}}
            )
            await grant_reward(referral["referrer_id"], "referral_reward")
    except Exception as e:
        print(f"Referral reward error: {e}")
    
    return {"message": "Email verified successfully!"}


@api_router.post("/player/send-verification-email")
async def send_verification_email_endpoint(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    user = await db.users.find_one({"id": current_user["user_id"]}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404)
    if user.get("email_verified"):
        raise HTTPException(status_code=400, detail="Email already verified")
    import secrets
    token = secrets.token_urlsafe(32)
    await db.users.update_one({"id": current_user["user_id"]}, {"$set": {"email_verification_token": token}})
    verification_link = f"https://www.soccermatch.app/verify-email/{token}"
    try:
        await send_email_verification(user["email"], user.get("name", "Player"), verification_link)
    except Exception as e:
        print(f"Email error: {e}")
    return {"message": "Verification email sent"}


# ============ PLAYER PREMIUM SUBSCRIPTION ============

@api_router.post("/stripe/create-premium-checkout")
@limiter.limit("20/minute")
async def create_premium_checkout(request: Request, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403, detail="Players only")
    
    player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if player and player.get("is_premium"):
        raise HTTPException(status_code=400, detail="Already a Premium subscriber")
    
    price_id = os.environ.get("STRIPE_PREMIUM_PRICE_ID")
    if not price_id:
        raise HTTPException(status_code=500, detail="Premium price not configured")
    
    user = await db.users.find_one({"id": current_user["user_id"]}, {"_id": 0})
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": price_id, "quantity": 1}],
            mode="subscription",
            success_url="https://www.soccermatch.app/player/credits?premium=success",
            cancel_url="https://www.soccermatch.app/player/credits?premium=cancelled",
            metadata={
                "user_id": current_user["user_id"],
                "type": "premium_subscription"
            },
            customer_email=user.get("email") if user else None
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

async def activate_premium(user_id: str, stripe_subscription_id: str, period_end: int = None):
    from datetime import datetime, timezone
    import time
    end_date = datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
    
    await db.players.update_one(
        {"user_id": user_id},
        {"$set": {
            "is_premium": True,
            "premium_status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "premium_started_at": datetime.now(timezone.utc).isoformat(),
            "premium_expires_at": end_date,
            "badges": ["premium_player"]
        }}
    )
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "plan_id": "player_premium",
            "plan_name": "Player Premium",
            "status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": end_date,
            "billing_cycle": "yearly"
        }},
        upsert=True
    )

async def grant_premium_credits(user_id: str, stripe_subscription_id: str):
    # Check if already granted for this subscription period
    existing = await db.credit_transactions.find_one({
        "user_id": user_id,
        "type": "premium_subscription_bonus",
        "reference": stripe_subscription_id
    })
    if existing:
        return False
    await add_credits(
        user_id,
        20,
        "premium_subscription_bonus",
        "Player Premium annual bonus credits",
        stripe_subscription_id
    )
    return True


# ============ CLUB SUBSCRIPTION SYSTEM ============

CLUB_PLAN_PRICE_IDS = {
    "club_amateur": os.environ.get("STRIPE_CLUB_AMATEUR_PRICE_ID"),
    "club_semi_pro": os.environ.get("STRIPE_CLUB_SEMIPRO_PRICE_ID"),
    "club_professional": os.environ.get("STRIPE_CLUB_PRO_PRICE_ID"),
}

CLUB_PLAN_NAMES = {
    "club_amateur": "Amateur Club",
    "club_semi_pro": "Semi-Professional Club",
    "club_professional": "Professional Club",
}

CLUB_SUB_STATUSES = [
    "pending_review", "qualification", "discovery_call", "proposal",
    "approved_awaiting_payment", "active", "past_due", "cancelled", "expired"
]

def recommend_club_plan(club: dict) -> str:
    category = (club.get("category") or club.get("club_type") or "").lower()
    league = (club.get("league") or "").lower()
    division = (club.get("division") or "").lower()
    text = f"{category} {league} {division}"
    if "professional" in text and "semi" not in text:
        return "club_professional"
    if "semi" in text:
        return "club_semi_pro"
    return "club_amateur"

@api_router.get("/club/subscription-status")
async def get_club_subscription_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "club":
        raise HTTPException(status_code=403)
    club = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not club:
        raise HTTPException(status_code=404)
    sub_status = club.get("club_sub_status", "pending_review")
    recommended = club.get("recommended_plan") or recommend_club_plan(club)
    return {
        "sub_status": sub_status,
        "recommended_plan": recommended,
        "active_plan": club.get("active_plan"),
        "has_access": sub_status == "active",
        "is_approved": sub_status in ("approved_awaiting_payment", "active"),
    }

@api_router.get("/college-agency/subscription-status")
async def get_college_agency_subscription_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "college_agency":
        raise HTTPException(status_code=403)
    org = await db.college_agencies.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not org:
        raise HTTPException(status_code=404)
    sub_status = org.get("club_sub_status", "pending_review")
    return {
        "sub_status": sub_status,
        "active_plan": org.get("active_plan"),
        "has_access": sub_status == "active",
        "is_approved": sub_status in ("approved_awaiting_payment", "active"),
    }

@api_router.post("/stripe/create-club-checkout")
@limiter.limit("20/minute")
async def create_club_checkout(request: Request, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "club":
        raise HTTPException(status_code=403, detail="Clubs only")
    
    club = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not club:
        raise HTTPException(status_code=404, detail="Club not found")
    
    if club.get("club_sub_status") not in ["approved_awaiting_payment", "active", "past_due", "cancelled", "expired"]:
        raise HTTPException(status_code=400, detail="Club must be approved before subscribing")
    
    plan_id = data.get("plan_id")
    price_id = CLUB_PLAN_PRICE_IDS.get(plan_id)
    if not price_id:
        raise HTTPException(status_code=400, detail="Invalid plan or price not configured")
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": price_id, "quantity": 1}],
            mode="subscription",
            success_url="https://www.soccermatch.app/club/dashboard?subscription=success",
            cancel_url="https://www.soccermatch.app/club/subscribe?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "type": "club_subscription",
                "plan_id": plan_id,
            },
            customer_email=club.get("email") or club.get("rep_email")
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

async def activate_club_subscription(user_id: str, plan_id: str, stripe_subscription_id: str, period_end: int = None):
    from datetime import datetime, timezone
    end_date = datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
    await db.clubs.update_one(
        {"user_id": user_id},
        {"$set": {
            "club_sub_status": "active",
            "active_plan": plan_id,
            "stripe_subscription_id": stripe_subscription_id,
            "subscription_started_at": datetime.now(timezone.utc).isoformat(),
            "subscription_expires_at": end_date,
        }}
    )
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "plan_id": plan_id,
            "plan_name": CLUB_PLAN_NAMES.get(plan_id, plan_id),
            "status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": end_date,
            "billing_cycle": "yearly"
        }},
        upsert=True
    )

@api_router.put("/admin/clubs/{club_id}/subscription")
async def admin_update_club_subscription(club_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update = {}
    if "club_sub_status" in data:
        update["club_sub_status"] = data["club_sub_status"]
    if "recommended_plan" in data:
        update["recommended_plan"] = data["recommended_plan"]
    if "active_plan" in data:
        update["active_plan"] = data["active_plan"]
    if update:
        await db.clubs.update_one({"user_id": club_id}, {"$set": update})
    return {"message": "Updated"}


# ============ AGENT SUBSCRIPTION SYSTEM ============

AGENT_PRICE_ID = os.environ.get("STRIPE_AGENT_PRICE_ID")

@api_router.get("/agent/subscription-status")
async def get_agent_subscription_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403)
    agent = await db.agents.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not agent:
        raise HTTPException(status_code=404)
    sub_status = agent.get("agent_sub_status", "pending_review")
    return {
        "sub_status": sub_status,
        "has_access": sub_status == "active",
    }

@api_router.post("/stripe/create-agent-checkout")
@limiter.limit("20/minute")
async def create_agent_checkout(request: Request, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    
    agent = await db.agents.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    
    if agent.get("agent_sub_status") not in ["approved_awaiting_payment", "active", "past_due", "cancelled", "expired"]:
        raise HTTPException(status_code=400, detail="Agent must be approved before subscribing")
    
    if not AGENT_PRICE_ID:
        raise HTTPException(status_code=500, detail="Agent plan price not configured")
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": AGENT_PRICE_ID, "quantity": 1}],
            mode="subscription",
            success_url="https://www.soccermatch.app/agent/dashboard?subscription=success",
            cancel_url="https://www.soccermatch.app/agent/subscribe?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "type": "agent_subscription",
                "plan_id": "agent_plan",
            },
            customer_email=agent.get("email")
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

async def activate_agent_subscription(user_id: str, stripe_subscription_id: str, period_end: int = None):
    from datetime import datetime, timezone
    end_date = datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
    await db.agents.update_one(
        {"user_id": user_id},
        {"$set": {
            "agent_sub_status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "subscription_started_at": datetime.now(timezone.utc).isoformat(),
            "subscription_expires_at": end_date,
            "badges": ["verified_licensed_agent"],
        }}
    )
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "plan_id": "agent_plan",
            "plan_name": "Agent Plan",
            "status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": end_date,
            "billing_cycle": "yearly"
        }},
        upsert=True
    )

@api_router.put("/admin/agents/{agent_id}/subscription")
async def admin_update_agent_subscription(agent_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update = {}
    if "agent_sub_status" in data:
        update["agent_sub_status"] = data["agent_sub_status"]
    if update:
        await db.agents.update_one({"user_id": agent_id}, {"$set": update})
        if data.get("agent_sub_status") == "active":
            await db.agents.update_one({"user_id": agent_id}, {"$set": {"badges": ["verified_licensed_agent"]}})
    return {"message": "Updated"}


# ============ COLLEGE SUBSCRIPTION SYSTEM ============

COLLEGE_PRICE_ID = os.environ.get("STRIPE_COLLEGE_PRICE_ID")

@api_router.get("/college/subscription-status")
async def get_college_subscription_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "college":
        raise HTTPException(status_code=403)
    college = await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not college:
        college = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not college:
        raise HTTPException(status_code=404)
    sub_status = college.get("college_sub_status", "pending_review")
    return {
        "sub_status": sub_status,
        "has_access": sub_status == "active",
        "is_approved": sub_status in ("approved_awaiting_payment", "active"),
    }

@api_router.post("/stripe/create-college-checkout")
@limiter.limit("20/minute")
async def create_college_checkout(request: Request, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "college":
        raise HTTPException(status_code=403, detail="Colleges only")
    
    college = await db.colleges.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not college:
        college = await db.clubs.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not college:
        raise HTTPException(status_code=404, detail="Institution not found")
    
    if college.get("college_sub_status") not in ["approved_awaiting_payment", "active", "past_due", "cancelled", "expired"]:
        raise HTTPException(status_code=400, detail="Institution must be approved before subscribing")
    
    if not COLLEGE_PRICE_ID:
        raise HTTPException(status_code=500, detail="College plan price not configured")
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": COLLEGE_PRICE_ID, "quantity": 1}],
            mode="subscription",
            success_url="https://www.soccermatch.app/club/dashboard?subscription=success",
            cancel_url="https://www.soccermatch.app/club/subscribe?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "type": "college_subscription",
                "plan_id": "college_plan",
            },
            customer_email=college.get("email") or college.get("rep_email")
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

async def activate_college_subscription(user_id: str, stripe_subscription_id: str, period_end: int = None):
    from datetime import datetime, timezone
    end_date = datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
    
    is_college_collection = await db.colleges.find_one({"user_id": user_id}, {"_id": 0})
    target_collection = db.colleges if is_college_collection else db.clubs
    
    await target_collection.update_one(
        {"user_id": user_id},
        {"$set": {
            "college_sub_status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "subscription_started_at": datetime.now(timezone.utc).isoformat(),
            "subscription_expires_at": end_date,
        }}
    )
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "plan_id": "college_plan",
            "plan_name": "College / University Plan",
            "status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": end_date,
            "billing_cycle": "yearly"
        }},
        upsert=True
    )

@api_router.put("/admin/colleges/{college_id}/subscription")
async def admin_update_college_subscription(college_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update = {}
    if "college_sub_status" in data:
        update["college_sub_status"] = data["college_sub_status"]
    if update:
        is_college = await db.colleges.find_one({"user_id": college_id}, {"_id": 0})
        target_collection = db.colleges if is_college else db.clubs
        await target_collection.update_one({"user_id": college_id}, {"$set": update})
    return {"message": "Updated"}


# ============ SPECIALIST SUBSCRIPTION SYSTEM ============

SPECIALIST_PRICE_ID = os.environ.get("STRIPE_SPECIALIST_PRICE_ID")

@api_router.get("/specialist/subscription-status")
async def get_specialist_subscription_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "specialist":
        raise HTTPException(status_code=403)
    specialist = await db.specialists.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not specialist:
        raise HTTPException(status_code=404)
    sub_status = specialist.get("specialist_sub_status", "pending_review")
    return {
        "sub_status": sub_status,
        "has_access": sub_status == "active",
    }

@api_router.post("/stripe/create-specialist-checkout")
@limiter.limit("20/minute")
async def create_specialist_checkout(request: Request, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "specialist":
        raise HTTPException(status_code=403, detail="Specialists only")
    
    specialist = await db.specialists.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not specialist:
        raise HTTPException(status_code=404, detail="Specialist not found")
    
    if specialist.get("specialist_sub_status") not in ["approved_awaiting_payment", "active", "past_due", "cancelled", "expired"]:
        raise HTTPException(status_code=400, detail="Specialist must be approved before subscribing")
    
    if not SPECIALIST_PRICE_ID:
        raise HTTPException(status_code=500, detail="Specialist plan price not configured")
    
    try:
        session = stripe.checkout.Session.create(
            payment_method_types=["card"],
            line_items=[{"price": SPECIALIST_PRICE_ID, "quantity": 1}],
            mode="subscription",
            success_url="https://www.soccermatch.app/specialist/dashboard?subscription=success",
            cancel_url="https://www.soccermatch.app/specialist/subscribe?cancelled=true",
            metadata={
                "user_id": current_user["user_id"],
                "type": "specialist_subscription",
                "plan_id": "specialist_plan",
            },
            customer_email=specialist.get("email")
        )
        return {"checkout_url": session.url, "session_id": session.id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

async def activate_specialist_subscription(user_id: str, stripe_subscription_id: str, period_end: int = None):
    from datetime import datetime, timezone
    end_date = datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
    await db.specialists.update_one(
        {"user_id": user_id},
        {"$set": {
            "specialist_sub_status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "subscription_started_at": datetime.now(timezone.utc).isoformat(),
            "subscription_expires_at": end_date,
            "badges": ["verified_specialist"],
        }}
    )
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {
            "user_id": user_id,
            "plan_id": "specialist_plan",
            "plan_name": "Specialist Plan",
            "status": "active",
            "stripe_subscription_id": stripe_subscription_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": end_date,
            "billing_cycle": "yearly"
        }},
        upsert=True
    )

@api_router.put("/admin/specialists/{specialist_id}/subscription")
async def admin_update_specialist_subscription(specialist_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update = {}
    if "specialist_sub_status" in data:
        update["specialist_sub_status"] = data["specialist_sub_status"]
    if update:
        await db.specialists.update_one({"user_id": specialist_id}, {"$set": update})
        if data.get("specialist_sub_status") == "active":
            await db.specialists.update_one({"user_id": specialist_id}, {"$set": {"badges": ["verified_specialist"]}})
    return {"message": "Updated"}


@api_router.delete("/admin/chat-requests/{request_id}")
async def admin_delete_chat_request(request_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Not an admin")
    result = await db.chat_requests.delete_one({"id": request_id})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Chat request not found")
    return {"message": "Chat request deleted"}


@api_router.get("/player/minor-status")
async def get_minor_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)
    player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404)
    is_minor = player.get("is_minor", False)
    form_received = player.get("parental_consent_form_received", False)
    return {
        "is_minor": is_minor,
        "parental_consent_form_received": form_received,
        "has_access": (not is_minor) or form_received,
    }

@api_router.put("/admin/players/{player_id}/parental-consent")
async def admin_update_parental_consent(player_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    received = bool(data.get("parental_consent_form_received", False))
    await db.players.update_one(
        {"user_id": player_id},
        {"$set": {"parental_consent_form_received": received}}
    )
    return {"message": "Updated"}


# ============ USER SAFETY REPORTING ============

REPORT_CATEGORIES = ["suspicious_behavior", "harassment", "inappropriate_communication", "other"]

@api_router.post("/reports")
async def create_report(data: dict, current_user: dict = Depends(get_current_user)):
    reported_user_id = data.get("reported_user_id")
    category = data.get("category")
    description = data.get("description", "")

    if not reported_user_id or not category:
        raise HTTPException(status_code=400, detail="reported_user_id and category are required")
    if not description or not description.strip():
        raise HTTPException(status_code=400, detail="Please describe what happened")
    if category not in REPORT_CATEGORIES:
        raise HTTPException(status_code=400, detail="Invalid category")
    if reported_user_id == current_user["user_id"]:
        raise HTTPException(status_code=400, detail="You cannot report yourself")

    reported_user = await db.users.find_one({"id": reported_user_id}, {"_id": 0})
    if not reported_user:
        raise HTTPException(status_code=404, detail="Reported user not found")

    report_doc = {
        "id": str(uuid.uuid4()),
        "reporter_id": current_user["user_id"],
        "reporter_role": current_user["role"],
        "reported_user_id": reported_user_id,
        "reported_role": reported_user.get("role"),
        "category": category,
        "description": description,
        "status": "open",
        "admin_notes": "",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.reports.insert_one(report_doc)

    try:
        await create_notification(
            "admin-001",
            "user_report",
            f"New report filed: {category.replace('_', ' ')}",
            {"report_id": report_doc["id"]}
        )
    except Exception:
        pass

    return {"message": "Report submitted. Our team will review it shortly."}

@api_router.get("/admin/reports")
async def get_all_reports(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    reports = await db.reports.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)

    # Enrich with display names for admin context only
    for r in reports:
        reporter = await db.users.find_one({"id": r["reporter_id"]}, {"_id": 0, "email": 1})
        reported = await db.users.find_one({"id": r["reported_user_id"]}, {"_id": 0, "email": 1})
        r["reporter_email"] = reporter.get("email") if reporter else None
        r["reported_email"] = reported.get("email") if reported else None

        for coll in [db.players, db.clubs, db.agents, db.specialists]:
            doc = await coll.find_one({"user_id": r["reported_user_id"]}, {"_id": 0, "name": 1})
            if doc:
                r["reported_name"] = doc.get("name")
                break
        for coll in [db.players, db.clubs, db.agents, db.specialists]:
            doc = await coll.find_one({"user_id": r["reporter_id"]}, {"_id": 0, "name": 1})
            if doc:
                r["reporter_name"] = doc.get("name")
                break

    return reports

@api_router.put("/admin/reports/{report_id}")
async def update_report(report_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    update = {}
    if "status" in data:
        update["status"] = data["status"]
    if "admin_notes" in data:
        update["admin_notes"] = data["admin_notes"]
    if update:
        await db.reports.update_one({"id": report_id}, {"$set": update})
    return {"message": "Updated"}

@api_router.put("/admin/users/{user_id}/account-status")
async def update_account_status(user_id: str, data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    status_value = data.get("status")
    if status_value not in ["active", "suspended", "banned"]:
        raise HTTPException(status_code=400, detail="Invalid status")
    await db.users.update_one({"id": user_id}, {"$set": {"account_status": status_value}})
    await db.players.update_one({"user_id": user_id}, {"$set": {"account_status": status_value}})
    return {"message": f"Account status set to {status_value}"}


# ============ SELF-SERVICE ACCOUNT DELETION ============

@api_router.post("/account/request-deletion")
async def request_account_deletion(data: dict, current_user: dict = Depends(get_current_user)):
    existing = await db.account_deletion_requests.find_one({
        "user_id": current_user["user_id"],
        "status": "pending"
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="A deletion request is already pending for this account")

    request_doc = {
        "id": str(uuid.uuid4()),
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "reason": data.get("reason", ""),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.account_deletion_requests.insert_one(request_doc)

    try:
        await create_notification(
            "admin-001",
            "account_deletion_request",
            f"A {current_user['role']} has requested account deletion",
            {"request_id": request_doc["id"]}
        )
    except Exception:
        pass

    return {"message": "Your deletion request has been submitted and will be processed by our team."}

@api_router.get("/account/deletion-status")
async def get_deletion_status(current_user: dict = Depends(get_current_user)):
    existing = await db.account_deletion_requests.find_one({
        "user_id": current_user["user_id"],
        "status": "pending"
    }, {"_id": 0})
    return {"has_pending_request": bool(existing), "request": existing}

@api_router.delete("/account/deletion-request")
async def cancel_deletion_request(current_user: dict = Depends(get_current_user)):
    await db.account_deletion_requests.delete_many({
        "user_id": current_user["user_id"],
        "status": "pending"
    })
    return {"message": "Deletion request cancelled"}

@api_router.get("/admin/account-deletion-requests")
async def get_all_deletion_requests(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    requests = await db.account_deletion_requests.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    for r in requests:
        user = await db.users.find_one({"id": r["user_id"]}, {"_id": 0, "email": 1})
        r["email"] = user.get("email") if user else None
        for coll in [db.players, db.clubs, db.agents, db.specialists, db.federations]:
            doc = await coll.find_one({"user_id": r["user_id"]}, {"_id": 0, "name": 1})
            if doc:
                r["name"] = doc.get("name")
                break
    return requests

@api_router.post("/admin/account-deletion-requests/{request_id}/approve")
async def approve_deletion_request(request_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    req = await db.account_deletion_requests.find_one({"id": request_id}, {"_id": 0})
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")

    user_id = req["user_id"]

    # Log deletion before removing data
    user = await db.users.find_one({"id": user_id}, {"_id": 0})
    role = req.get("role", "unknown")
    profile = None
    for coll in [db.players, db.clubs, db.agents, db.specialists, db.federations]:
        profile = await coll.find_one({"user_id": user_id}, {"_id": 0, "name": 1, "email": 1})
        if profile:
            break
    await db.deleted_accounts_log.insert_one({
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "role": role,
        "name": profile.get("name") if profile else None,
        "email": user.get("email") if user else None,
        "reason": req.get("reason", ""),
        "deleted_at": datetime.now(timezone.utc).isoformat(),
        "deleted_by": current_user["user_id"],
        "request_id": request_id,
    })

    await db.users.delete_one({"user_id": user_id})
    await db.players.delete_one({"user_id": user_id})
    await db.clubs.delete_one({"user_id": user_id})
    await db.federations.delete_one({"user_id": user_id})
    await db.agents.delete_one({"user_id": user_id})
    await db.specialists.delete_one({"user_id": user_id})
    await db.applications.delete_many({"$or": [{"player_id": user_id}, {"club_id": user_id}]})
    await db.credit_transactions.delete_many({"user_id": user_id})
    await db.favorites.delete_many({"$or": [{"player_id": user_id}, {"org_id": user_id}]})
    await db.notifications.delete_many({"user_id": user_id})
    await db.subscriptions.delete_many({"user_id": user_id})
    await db.reports.delete_many({"$or": [{"reporter_id": user_id}, {"reported_user_id": user_id}]})
    await db.chat_requests.delete_many({"$or": [{"player_id": user_id}, {"requester_id": user_id}]})
    await db.account_deletion_requests.delete_many({"user_id": user_id})

    return {"message": "Account deleted"}

@api_router.post("/admin/account-deletion-requests/{request_id}/dismiss")
async def dismiss_deletion_request(request_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    await db.account_deletion_requests.update_one(
        {"id": request_id},
        {"$set": {"status": "dismissed"}}
    )
    return {"message": "Request dismissed"}


# ============ FEDERATION ACCESS (manually approved, no Stripe) ============

@api_router.get("/federation/access-status")
async def get_federation_access_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "federation":
        raise HTTPException(status_code=403)
    fed = await db.federations.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not fed:
        # Federation doc missing - check users collection as fallback
        user = await db.users.find_one({"id": current_user["user_id"]}, {"_id": 0})
        if user and user.get("approved"):
            return {"has_access": True}
        return {"has_access": False}
    has_access = bool(fed.get("approved", False))
    return {"has_access": has_access}


@api_router.get("/player/analytics")
async def get_player_analytics(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "player":
        raise HTTPException(status_code=403)

    player = await db.players.find_one({"user_id": current_user["user_id"]}, {"_id": 0})
    if not player:
        raise HTTPException(status_code=404)

    if not player.get("is_premium"):
        raise HTTPException(status_code=403, detail="Advanced analytics requires Player Premium")

    from datetime import datetime, timezone, timedelta

    # Total profile views (all-time)
    total_views = await db.notifications.count_documents({
        "user_id": current_user["user_id"],
        "type": "profile_viewed"
    })

    # Views in the last 30 days, bucketed by day for a simple trend
    thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%S")
    recent_views = await db.notifications.find({
        "user_id": current_user["user_id"],
        "type": "profile_viewed",
        "created_at": {"$gte": thirty_days_ago}
    }, {"_id": 0, "created_at": 1, "data": 1}).to_list(1000)

    views_by_day = {}
    for v in recent_views:
        day = v["created_at"][:10]
        views_by_day[day] = views_by_day.get(day, 0) + 1

    # All-time viewer breakdown by org level
    all_views = await db.notifications.find({
        "user_id": current_user["user_id"],
        "type": "profile_viewed"
    }, {"_id": 0, "data": 1}).to_list(1000)

    viewer_breakdown = {}
    for v in all_views:
        viewer_id = v.get("data", {}).get("viewer_id")
        viewer_role = v.get("data", {}).get("viewer_role", "unknown")
        if viewer_id:
            # Look up the org level
            org = None
            if viewer_role == "club":
                org = await db.clubs.find_one({"user_id": viewer_id}, {"_id": 0, "playing_level": 1})
            elif viewer_role == "college":
                org = await db.clubs.find_one({"user_id": viewer_id}, {"_id": 0, "playing_level": 1})
            elif viewer_role == "college_agency":
                level_label = "College Agency"
                viewer_breakdown[level_label] = viewer_breakdown.get(level_label, 0) + 1
                continue
            elif viewer_role == "federation":
                level_label = "Federation"
                viewer_breakdown[level_label] = viewer_breakdown.get(level_label, 0) + 1
                continue
            elif viewer_role == "agent":
                level_label = "Agent"
                viewer_breakdown[level_label] = viewer_breakdown.get(level_label, 0) + 1
                continue

            if org and org.get("playing_level"):
                level_label = org["playing_level"]
            else:
                level_label = viewer_role.capitalize()
            viewer_breakdown[level_label] = viewer_breakdown.get(level_label, 0) + 1

    # Favorites count - how many orgs have favorited this player
    favorites_count = await db.favorites.count_documents({"player_id": current_user["user_id"]})

    # Opportunity matches - published opportunities matching this player's position
    matching_opportunities = await db.opportunities.count_documents({
        "status": "published",
        "position": player.get("position")
    }) if player.get("position") else 0

    return {
        "total_views": total_views,
        "views_last_30_days": len(recent_views),
        "views_by_day": views_by_day,
        "viewer_breakdown": viewer_breakdown,
        "favorites_count": favorites_count,
        "matching_opportunities": matching_opportunities,
        "profile_completion": player.get("completion_score", 0),
        "playing_level": player.get("playing_level", None),
    }


@api_router.get("/opportunities/{opportunity_id}/detail")
async def get_opportunity_detail(opportunity_id: str, current_user: dict = Depends(get_current_user)):
    opp = await db.opportunities.find_one({"id": opportunity_id}, {"_id": 0})
    if not opp:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    opp["applicants_count"] = await db.applications.count_documents({"opportunity_id": opportunity_id})

    # Track view when a player opens the detail page (not on list browsing)
    if current_user["role"] == "player":
        await db.opportunity_views.insert_one({
            "id": str(uuid.uuid4()),
            "opportunity_id": opportunity_id,
            "player_id": current_user["user_id"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

    if current_user["role"] == "player":
        anonymized = await anonymize_opportunities([opp], db)
        return anonymized[0] if anonymized else opp

    return opp


@api_router.get("/club/opportunities/analytics")
async def get_org_opportunity_analytics(current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "federation", "college"]:
        raise HTTPException(status_code=403)

    opportunities = await db.opportunities.find(
        {"club_id": current_user["user_id"]}, {"_id": 0}
    ).sort("created_at", -1).to_list(1000)

    results = []
    for opp in opportunities:
        views = await db.opportunity_views.count_documents({"opportunity_id": opp["id"]})
        applications = await db.applications.count_documents({"opportunity_id": opp["id"]})
        conversion_rate = round((applications / views) * 100, 1) if views > 0 else 0

        results.append({
            "opportunity_id": opp["id"],
            "position": opp.get("position"),
            "league_level": opp.get("league_level"),
            "status": opp.get("status"),
            "credit_cost": opp.get("credit_cost"),
            "created_at": opp.get("created_at"),
            "views": views,
            "applications": applications,
            "conversion_rate": conversion_rate,
        })

    total_views = sum(r["views"] for r in results)
    total_applications = sum(r["applications"] for r in results)

    return {
        "opportunities": results,
        "total_views": total_views,
        "total_applications": total_applications,
        "overall_conversion_rate": round((total_applications / total_views) * 100, 1) if total_views > 0 else 0,
    }


@api_router.post("/club/request-deletion")
async def club_request_deletion(data: dict, current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "college", "agent", "specialist", "federation"]:
        raise HTTPException(status_code=403)
    existing = await db.account_deletion_requests.find_one({
        "user_id": current_user["user_id"],
        "status": "pending"
    }, {"_id": 0})
    if existing:
        raise HTTPException(status_code=400, detail="A deletion request is already pending")
    request_doc = {
        "id": str(uuid.uuid4()),
        "user_id": current_user["user_id"],
        "role": current_user["role"],
        "reason": data.get("reason", ""),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.account_deletion_requests.insert_one(request_doc)
    try:
        await create_notification(
            "admin-001",
            "account_deletion_request",
            f"A {current_user['role']} has requested account deletion",
            {"request_id": request_doc["id"]}
        )
    except Exception:
        pass
    return {"message": "Your deletion request has been submitted and will be processed by our team."}

@api_router.get("/club/deletion-status")
async def club_deletion_status(current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "college", "agent", "specialist", "federation"]:
        raise HTTPException(status_code=403)
    existing = await db.account_deletion_requests.find_one({
        "user_id": current_user["user_id"],
        "status": "pending"
    }, {"_id": 0})
    return {"has_pending_request": bool(existing)}

@api_router.delete("/club/deletion-request")
async def cancel_club_deletion_request(current_user: dict = Depends(get_current_user)):
    if current_user["role"] not in ["club", "college", "agent", "specialist", "federation"]:
        raise HTTPException(status_code=403)
    await db.account_deletion_requests.delete_many({
        "user_id": current_user["user_id"],
        "status": "pending"
    })
    return {"message": "Deletion request cancelled"}


@api_router.get("/admin/deleted-accounts-log")
async def get_deleted_accounts_log(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403)
    logs = await db.deleted_accounts_log.find({}, {"_id": 0}).sort("deleted_at", -1).to_list(1000)
    return logs


# ============ PASSWORD RESET ============

@api_router.post("/auth/forgot-password")
@limiter.limit("5/minute")
async def forgot_password(request: Request, data: dict):
    email = data.get("email", "").lower().strip()
    if not email:
        raise HTTPException(status_code=400, detail="Email is required")

    user = await db.users.find_one({"email": email}, {"_id": 0})
    # Always return success even if email not found (security best practice)
    if not user:
        return {"message": "If this email exists, a reset link has been sent."}

    token = str(uuid.uuid4())
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

    await db.users.update_one(
        {"email": email},
        {"$set": {"reset_token": token, "reset_token_expires": expires_at}}
    )

    reset_link = f"https://www.soccermatch.app/reset-password/{token}"
    try:
        await send_password_reset(email, reset_link)
    except Exception as e:
        logger.error(f"Password reset email error for {email}: {e}")

    return {"message": "If this email exists, a reset link has been sent."}

@api_router.post("/auth/reset-password")
async def reset_password(data: dict):
    token = data.get("token", "")
    new_password = data.get("password", "")

    if not token or not new_password:
        raise HTTPException(status_code=400, detail="Token and password are required")
    if len(new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    user = await db.users.find_one({"reset_token": token}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link")

    expires_at = user.get("reset_token_expires")
    if expires_at and datetime.fromisoformat(expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Reset link has expired. Please request a new one.")

    hashed = hash_password(new_password)
    await db.users.update_one(
        {"reset_token": token},
        {"$set": {"password": hashed, "password_hash": hashed}, "$unset": {"reset_token": "", "reset_token_expires": ""}}
    )

    return {"message": "Password updated successfully. You can now log in."}

@api_router.get("/specialists/{specialist_id}")
async def get_specialist_by_id(specialist_id: str, current_user: dict = Depends(get_current_user)):
    spec = await db.specialists.find_one({"user_id": specialist_id}, {"_id": 0, "email": 0, "phone": 0})
    if not spec:
        raise HTTPException(status_code=404, detail="Specialist not found")
    return spec

@api_router.get("/specialists")
async def get_specialists(current_user: dict = Depends(get_current_user)):
    """Get all approved specialists for players to browse"""
    specialists = await db.specialists.find({"approved": True}, {"_id": 0, "email": 0, "phone": 0}).to_list(100)
    return specialists


# ============ REPRESENTATION REQUEST ENDPOINTS ============

class RepresentationRequestCreate(BaseModel):
    player_id: str
    message: Optional[str] = None

class RepresentationRequestRespond(BaseModel):
    status: str  # "accepted" or "declined"

@api_router.post("/representation-requests")
async def send_representation_request(
    req: RepresentationRequestCreate,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'agent':
        raise HTTPException(status_code=403, detail="Only agents can send representation requests")
    existing = await db.representation_requests.find_one({
        "agent_id": current_user['user_id'],
        "player_id": req.player_id,
        "status": "pending"
    })
    if existing:
        raise HTTPException(status_code=409, detail="You already have a pending request with this player")
    agent = await db.agents.find_one({"user_id": current_user['user_id']}, {"_id": 0})
    agent_name = agent.get("name", "An agent") if agent else "An agent"
    agency_name = agent.get("agency_name", "") if agent else ""
    request_doc = {
        "id": str(uuid.uuid4()),
        "agent_id": current_user['user_id'],
        "player_id": req.player_id,
        "message": req.message,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.representation_requests.insert_one(request_doc)
    request_doc.pop("_id", None)
    notif_msg = f"{agent_name}{' from ' + agency_name if agency_name else ''} has sent you a representation request"
    await create_notification(req.player_id, "representation_request", notif_msg, {"agent_id": current_user['user_id']})
    return request_doc


@api_router.get("/representation-requests/my")
async def get_my_representation_requests(current_user: dict = Depends(get_current_user)):
    if current_user['role'] == 'agent':
        requests = await db.representation_requests.find(
            {"agent_id": current_user['user_id']}, {"_id": 0}
        ).sort("created_at", -1).to_list(100)
        for r in requests:
            player = await db.players.find_one(
                {"user_id": r["player_id"]},
                {"_id": 0, "name": 1, "position": 1, "nationality": 1, "profile_picture": 1}
            )
            r["player_info"] = player or {}
        return requests
    elif current_user['role'] == 'player':
        requests = await db.representation_requests.find(
            {"player_id": current_user['user_id']}, {"_id": 0}
        ).sort("created_at", -1).to_list(100)
        for r in requests:
            agent = await db.agents.find_one(
                {"user_id": r["agent_id"]},
                {"_id": 0, "name": 1, "agency_name": 1, "country": 1, "profile_picture": 1,
                 "license_number": 1, "years_experience": 1, "primary_market": 1}
            )
            r["agent_info"] = agent or {}
        return requests
    else:
        raise HTTPException(status_code=403, detail="Not authorized")


@api_router.put("/representation-requests/{request_id}/respond")
async def respond_to_representation_request(
    request_id: str,
    response: RepresentationRequestRespond,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] != 'player':
        raise HTTPException(status_code=403, detail="Only players can respond to representation requests")
    if response.status not in ("accepted", "declined"):
        raise HTTPException(status_code=400, detail="Status must be 'accepted' or 'declined'")
    req = await db.representation_requests.find_one({"id": request_id, "player_id": current_user['user_id']})
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")
    if req["status"] != "pending":
        raise HTTPException(status_code=409, detail="Request already responded to")
    await db.representation_requests.update_one(
        {"id": request_id},
        {"$set": {"status": response.status, "responded_at": datetime.now(timezone.utc).isoformat()}}
    )
    player = await db.players.find_one({"user_id": current_user['user_id']}, {"_id": 0, "name": 1})
    player_name = player.get("name", "A player") if player else "A player"
    action = "accepted" if response.status == "accepted" else "declined"
    await create_notification(
        req["agent_id"], "representation_response",
        f"{player_name} has {action} your representation request",
        {"player_id": current_user['user_id'], "status": response.status}
    )
    return {"message": f"Request {action}"}


@api_router.get("/agents/{agent_id}")
async def get_agent_by_id(agent_id: str, current_user: dict = Depends(get_current_user)):
    """Get a single approved agent's public profile"""
    agent = await db.agents.find_one(
        {"user_id": agent_id, "approved": True},
        {"_id": 0, "email": 0, "phone": 0, "rep_email": 0, "rep_phone": 0, "license_document": 0}
    )
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    agent.setdefault("license_verified", False)
    return agent


@api_router.get("/agents")
async def get_agents(current_user: dict = Depends(get_current_user)):
    """Get all approved agents for players to browse"""
    agents = await db.agents.find(
        {"approved": True},
        {"_id": 0, "email": 0, "phone": 0, "rep_email": 0, "rep_phone": 0, "license_document": 0}
    ).to_list(200)
    for a in agents:
        a.setdefault("license_verified", False)
    return agents


# ─── Agent Portfolio ───────────────────────────────────────────────────────────

class PortfolioEntryCreate(BaseModel):
    player_id: str
    signed_date: Optional[str] = None
    contract_end_date: Optional[str] = None
    notes: Optional[str] = None
    status: str = "active"

class PortfolioEntryUpdate(BaseModel):
    signed_date: Optional[str] = None
    contract_end_date: Optional[str] = None
    notes: Optional[str] = None
    status: Optional[str] = None

@api_router.post("/agent/portfolio")
async def add_portfolio_player(entry: PortfolioEntryCreate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    agent_id = current_user["user_id"]
    existing = await db.agent_portfolio.find_one({"agent_id": agent_id, "player_id": entry.player_id})
    if existing:
        raise HTTPException(status_code=400, detail="Player already in portfolio")
    player = await db.players.find_one({"user_id": entry.player_id}, {"_id": 0, "name": 1})
    player_name = player.get("name", "Unknown") if player else "Unknown"
    doc = {
        "id": str(uuid.uuid4()),
        "agent_id": agent_id,
        "player_id": entry.player_id,
        "player_name": player_name,
        "signed_date": entry.signed_date,
        "contract_end_date": entry.contract_end_date,
        "notes": entry.notes,
        "status": entry.status,
        "created_at": datetime.utcnow().isoformat(),
    }
    await db.agent_portfolio.insert_one(doc)
    doc.pop("_id", None)
    return doc

@api_router.get("/agent/portfolio")
async def get_portfolio(current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    entries = await db.agent_portfolio.find({"agent_id": current_user["user_id"]}, {"_id": 0}).to_list(200)
    player_ids = [e["player_id"] for e in entries]
    players = await db.players.find(
        {"user_id": {"$in": player_ids}},
        {"_id": 0, "user_id": 1, "name": 1, "position": 1, "nationality": 1, "age": 1,
         "current_club": 1, "playing_level": 1, "profile_picture": 1, "representation_status": 1}
    ).to_list(200)
    player_map = {p["user_id"]: p for p in players}
    result = []
    for e in entries:
        e["player"] = player_map.get(e["player_id"], {})
        result.append(e)
    return result

@api_router.put("/agent/portfolio/{entry_id}")
async def update_portfolio_entry(entry_id: str, update: PortfolioEntryUpdate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    set_data = {k: v for k, v in update.dict().items() if v is not None}
    if not set_data:
        raise HTTPException(status_code=400, detail="No fields to update")
    result = await db.agent_portfolio.update_one(
        {"id": entry_id, "agent_id": current_user["user_id"]},
        {"$set": set_data}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Entry not found")
    return {"success": True}

@api_router.delete("/agent/portfolio/{entry_id}")
async def delete_portfolio_entry(entry_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    result = await db.agent_portfolio.delete_one({"id": entry_id, "agent_id": current_user["user_id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Entry not found")
    return {"success": True}

@api_router.get("/agent/portfolio/{player_id}/applications")
async def get_portfolio_player_applications(player_id: str, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "agent":
        raise HTTPException(status_code=403, detail="Agents only")
    entry = await db.agent_portfolio.find_one({"agent_id": current_user["user_id"], "player_id": player_id})
    if not entry:
        raise HTTPException(status_code=404, detail="Player not in portfolio")
    applications = await db.applications.find({"player_id": player_id}, {"_id": 0}).sort("created_at", -1).to_list(50)
    opp_ids = list({a.get("opportunity_id") for a in applications if a.get("opportunity_id")})
    opps = await db.opportunities.find({"id": {"$in": opp_ids}}, {"_id": 0, "id": 1, "title": 1, "club_name": 1, "location": 1}).to_list(50)
    opp_map = {o["id"]: o for o in opps}
    for a in applications:
        a["opportunity"] = opp_map.get(a.get("opportunity_id"), {})
    return applications


fastapi_app.include_router(api_router)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@fastapi_app.on_event("startup")
async def create_db_indexes():
    """Create MongoDB indexes matching the application's actual query patterns.
    Run on every startup - create_index is idempotent if the index already exists."""
    try:
        await db.users.create_index("email", unique=True)
        await db.users.create_index("id")

        await db.players.create_index("user_id", unique=True)
        await db.players.create_index("approved")
        await db.players.create_index("is_minor")
        await db.players.create_index("is_premium")

        await db.clubs.create_index("user_id", unique=True)
        await db.clubs.create_index("status")
        await db.clubs.create_index("approved")

        await db.agents.create_index("user_id", unique=True)
        await db.specialists.create_index("user_id", unique=True)
        await db.federations.create_index("user_id", unique=True)

        await db.opportunities.create_index("club_id")
        await db.opportunities.create_index("status")
        await db.opportunities.create_index("deadline")

        await db.applications.create_index("opportunity_id")
        await db.applications.create_index("player_id")
        await db.applications.create_index("club_id")

        await db.credit_transactions.create_index("user_id")
        await db.credit_transactions.create_index("reference")

        await db.subscriptions.create_index("user_id", unique=True)

        await db.notifications.create_index("user_id")
        await db.notifications.create_index([("user_id", 1), ("type", 1)])

        await db.favorites.create_index("player_id")
        await db.favorites.create_index("org_id")

        await db.reports.create_index("reported_user_id")
        await db.reports.create_index("status")

        await db.account_deletion_requests.create_index("user_id")
        await db.account_deletion_requests.create_index("status")

        await db.opportunity_views.create_index("opportunity_id")

        logger.info("MongoDB indexes verified/created successfully")
    except Exception as e:
        logger.error(f"Index creation error: {e}")


@fastapi_app.on_event("startup")
async def start_background_jobs():
    asyncio.create_task(check_unread_messages_job())
    asyncio.create_task(check_unviewed_applications_job())

@fastapi_app.on_event("startup")
async def migrate_news_college_agency():
    """Idempotent: add college_agency to all existing news posts that don't have it."""
    await db.news.update_many(
        {"target_roles": {"$nin": ["college_agency"]}},
        {"$addToSet": {"target_roles": "college_agency"}}
    )


@fastapi_app.on_event("shutdown")
async def shutdown_db_client():
    client.close()

# Wrap FastAPI with Socket.IO
socket_app = socketio.ASGIApp(sio, other_asgi_app=fastapi_app, socketio_path='/api/socket.io')
app = socket_app