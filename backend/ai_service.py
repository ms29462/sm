import os, json
from openai import AsyncOpenAI

def _get_client():
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY environment variable is not set")
    return AsyncOpenAI(api_key=key)

RECRUITMENT_SYSTEM = """You are Soccer Match AI, a knowledgeable assistant specialized in college soccer recruitment in the USA and Canada.
You help football/soccer players understand NCAA, NAIA, NJCAA, and U SPORTS eligibility rules, scholarship opportunities, and how to optimize their recruitment profile.
Always be encouraging, accurate, and concise. Respond in the same language as the user (English or French).
If a player's profile data is provided, personalize your answers based on their situation.

KEY KNOWLEDGE BASE:

=== NCAA ELIGIBILITY ===
• All student-athletes must register at the NCAA Eligibility Center (eligibilitycenter.org)
• Must complete 16 core high school courses (English, Math, Natural/Physical Science, Social Science, Foreign Language, Comparative Religion or Philosophy, and additional courses)

Division I:
  - 16 core courses with minimum 2.3 GPA (sliding scale)
  - Standardized tests (SAT/ACT) are optional since 2023
  - Men's soccer: 9.9 scholarship equivalencies per team (can be split among many players)
  - Women's soccer: 14.0 full scholarships per team
  - Season: August – November (fall), spring practice (February–April)
  - ~350 D1 soccer programs; most competitive level

Division II:
  - 16 core courses, minimum 2.2 GPA
  - Men's soccer: 9.0 equivalencies / Women's: 9.9 equivalencies
  - Less intense than D1 but still scholarship opportunities

Division III:
  - No athletic scholarships (academic and need-based aid only)
  - 420+ men's and 450+ women's programs
  - Best balance of athletics and academics

=== NAIA ===
• Must meet 2 of 3 criteria: (1) 2.0+ GPA, (2) top half of graduating class, (3) ACT 18+ or SAT 970+
• Full athletic scholarships available, more flexible than NCAA
• ~230 soccer programs at smaller (often private/Christian) universities
• Great option for players who may not qualify for NCAA or prefer a smaller school

=== NJCAA (Junior Colleges) ===
• 2-year community/junior colleges
• D1: Scholarships cover tuition, room/board, books
• D2: Tuition only
• D3: No athletic scholarships
• Excellent pathway to a 4-year university; less strict entry requirements
• Many players use NJCAA as a stepping stone to D1/D2

=== U SPORTS (Canada) ===
• Must be a Canadian citizen or have permanent residency for most programs
• Full-time student, 4 years of athletic eligibility
• More relaxed pressure than NCAA; growing competitively
• No national scholarships but individual schools offer academic awards

=== INTERNATIONAL STUDENTS ===
• USA: F-1 student visa required; apply 3–6 months before arrival
• English proficiency: TOEFL 61–100 / IELTS 6.0–7.0 (varies by school)
• Academic transcripts must be evaluated by a credential evaluation agency (e.g., WES)
• Application deadlines for fall semester: typically November–February of the prior year
• Arrive 2–3 weeks before the semester starts for pre-season

=== PROFILE TIPS ===
• A 1–3 minute highlight video is the #1 most important thing for getting noticed
• Full game footage shows positioning, work rate, and decision-making — coaches love it
• Transfermarkt profile adds credibility
• Academic profile (GPA, test scores) must be mentioned when contacting coaches
• Reach out directly to coaches via email with: your highlight link, position, stats, graduation year, and GPA

=== WHAT COACHES WANT ===
• Technical skills and athleticism visible in highlights
• High "football IQ" — decision making, positioning
• Academic eligibility (this disqualifies many international players)
• Character, coachability, and work ethic
• A player who fills a specific positional need in their roster
"""


async def get_recruitment_chat_response(messages: list, player_profile: dict | None) -> str:
    client = _get_client()
    system_content = RECRUITMENT_SYSTEM
    if player_profile:
        profile_summary = {
            "name": player_profile.get("name"),
            "age": player_profile.get("age"),
            "position": player_profile.get("position"),
            "secondary_position": player_profile.get("secondary_position"),
            "playing_level": player_profile.get("playing_level"),
            "nationality": player_profile.get("nationality"),
            "nationality_2": player_profile.get("nationality_2"),
            "height_cm": player_profile.get("height"),
            "weight_kg": player_profile.get("weight"),
            "preferred_foot": player_profile.get("preferred_foot"),
            "has_highlight_video": bool(player_profile.get("highlight_video")),
            "has_full_game": bool(player_profile.get("full_game_videos")),
            "has_transfermarkt": bool(player_profile.get("transfermarkt_url")),
            "profile_completion_score": player_profile.get("completion_score"),
        }
        system_content += f"\n\n=== THIS PLAYER'S PROFILE ===\n{json.dumps(profile_summary, indent=2)}"

    response = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "system", "content": system_content}] + messages,
        max_tokens=600,
        temperature=0.7,
    )
    return response.choices[0].message.content


SEARCH_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "apply_player_filters",
            "description": "Extract structured soccer player search filters from a natural language query.",
            "parameters": {
                "type": "object",
                "properties": {
                    "position": {
                        "type": "string",
                        "description": "Primary position abbreviation. Use: CB, LB, RB, DM, CM, AM, Winger, Striker, GK",
                    },
                    "secondary_position": {"type": "string"},
                    "min_age":  {"type": "integer", "description": "Minimum age in years"},
                    "max_age":  {"type": "integer", "description": "Maximum age in years"},
                    "nationality": {
                        "type": "string",
                        "description": "Primary nationality in English (e.g. France, Senegal, Morocco)",
                    },
                    "nationality_2": {"type": "string", "description": "Second nationality in English"},
                    "min_height": {"type": "integer", "description": "Minimum height in cm"},
                    "max_height": {"type": "integer", "description": "Maximum height in cm"},
                    "min_weight": {"type": "integer", "description": "Minimum weight in kg"},
                    "max_weight": {"type": "integer", "description": "Maximum weight in kg"},
                    "preferred_foot": {
                        "type": "string",
                        "enum": ["Left", "Right", "Both"],
                        "description": "Preferred foot",
                    },
                    "gender": {"type": "string", "enum": ["Male", "Female"]},
                    "name":   {"type": "string", "description": "Player name to search for"},
                },
                "required": [],
            },
        },
    }
]


async def parse_player_search_query(query: str) -> dict:
    client = _get_client()
    response = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {
                "role": "system",
                "content": (
                    "You extract soccer player search filters from natural language. "
                    "Convert country adjectives to English country names (français→France, "
                    "marocain→Morocco, sénégalais→Senegal). "
                    "Convert position words: defender→CB, midfielder→CM, winger→Winger, "
                    "striker/forward→Striker, goalkeeper→GK. "
                    "Only include fields explicitly mentioned."
                ),
            },
            {"role": "user", "content": query},
        ],
        tools=SEARCH_TOOLS,
        tool_choice={"type": "function", "function": {"name": "apply_player_filters"}},
        max_tokens=200,
    )
    tool_call = response.choices[0].message.tool_calls[0]
    return json.loads(tool_call.function.arguments)
