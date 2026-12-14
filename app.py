import os
import re
import uuid
from urllib.parse import urlencode
import requests
import streamlit as st
from groq import Groq

# ==============================================================================
# 1. PAGE CONFIG & MINIMALIST UI STYLING
# ==============================================================================
st.set_page_config(
    page_title="LinkedIn Post Agent",
    page_icon="💼",
    layout="centered",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
    <style>
        #MainMenu {visibility: hidden;}
        footer {visibility: hidden;}
        header {visibility: hidden;}
        .block-container {
            padding-top: 2rem;
            padding-bottom: 2rem;
            max-width: 720px;
        }
        .stButton > button {
            border-radius: 8px;
            font-weight: 600;
            padding: 0.55rem 1.2rem;
        }
        .char-counter {
            font-size: 0.85rem;
            color: #666666;
            text-align: right;
            margin-top: -0.5rem;
            margin-bottom: 1rem;
        }
    </style>
    """,
    unsafe_allow_html=True,
)


# ==============================================================================
# 2. DEVELOPER CONFIGURATION & ASCII SANITIZATION
# ==============================================================================
def get_clean_secret(key: str) -> str:
    """Reads secret from st.secrets or os.environ and strips non-ASCII chars."""
    raw_val = ""
    try:
        if key in st.secrets:
            raw_val = str(st.secrets[key])
    except Exception:
        pass

    if not raw_val:
        raw_val = os.environ.get(key, "")

    # Strip whitespace and any accidental non-ASCII characters (prevents httpx header crashes)
    cleaned = "".join(ch for ch in raw_val if ord(ch) < 128).strip()
    return cleaned


GROQ_API_KEY = get_clean_secret("GROQ_API_KEY")
LINKEDIN_CLIENT_ID = get_clean_secret("LINKEDIN_CLIENT_ID")
LINKEDIN_CLIENT_SECRET = get_clean_secret("LINKEDIN_CLIENT_SECRET")
LINKEDIN_REDIRECT_URI = get_clean_secret("LINKEDIN_REDIRECT_URI")

LINKEDIN_AUTH_URL = "https://www.linkedin.com/oauth/v2/authorization"
LINKEDIN_TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
LINKEDIN_USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
LINKEDIN_POSTS_URL = "https://api.linkedin.com/rest/posts"
LINKEDIN_API_VERSION = "202606"


def validate_server_config() -> list[str]:
    missing = []
    if not GROQ_API_KEY:
        missing.append("GROQ_API_KEY")
    if not LINKEDIN_CLIENT_ID:
        missing.append("LINKEDIN_CLIENT_ID")
    if not LINKEDIN_CLIENT_SECRET:
        missing.append("LINKEDIN_CLIENT_SECRET")
    if not LINKEDIN_REDIRECT_URI:
        missing.append("LINKEDIN_REDIRECT_URI")
    return missing


# ==============================================================================
# 3. LINKEDIN NATIVE FORMATTING ENGINE (UNICODE + REGEX)
# ==============================================================================
def _to_unicode_style(text: str, style: str) -> str:
    """Converts ASCII alphanumeric characters to Mathematical Sans-Serif Unicode."""
    result = []
    for ch in text:
        code = ord(ch)
        if style == "bold":
            if 65 <= code <= 90:  # A-Z -> 0x1D5D4
                result.append(chr(0x1D5D4 + (code - 65)))
            elif 97 <= code <= 122:  # a-z -> 0x1D5EE
                result.append(chr(0x1D5EE + (code - 97)))
            elif 48 <= code <= 57:  # 0-9 -> 0x1D7EC
                result.append(chr(0x1D7EC + (code - 48)))
            else:
                result.append(ch)
        elif style == "italic":
            if 65 <= code <= 90:  # A-Z -> 0x1D608
                result.append(chr(0x1D608 + (code - 65)))
            elif 97 <= code <= 122:  # a-z -> 0x1D622
                result.append(chr(0x1D622 + (code - 97)))
            else:
                result.append(ch)
        elif style == "bold_italic":
            if 65 <= code <= 90:  # A-Z -> 0x1D63C
                result.append(chr(0x1D63C + (code - 65)))
            elif 97 <= code <= 122:  # a-z -> 0x1D656
                result.append(chr(0x1D656 + (code - 97)))
            else:
                result.append(ch)
        else:
            result.append(ch)
    return "".join(result)


def format_for_linkedin(text: str) -> str:
    """
    Transforms Markdown syntax into LinkedIn-native Unicode styling and clean bullets.
    Safe against URL corruption (http://, https://).
    """
    if not text:
        return ""

    # 1. Remove Markdown code fences (```lang ... ```) while keeping inner text
    text = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", text)
    text = text.replace("```", "")

    # 2. Remove horizontal rules (---, ***, ___) on standalone lines
    text = re.sub(r"^\s*([-*_]){3,}\s*$", "", text, flags=re.MULTILINE)

    # 3. Convert Markdown headings (# Heading) to Unicode Bold
    text = re.sub(
        r"^\s{0,3}#{1,6}\s+(.+)$",
        lambda m: _to_unicode_style(m.group(1).strip(), "bold"),
        text,
        flags=re.MULTILINE,
    )

    # 4. Convert ***bold italic*** and ___bold italic___ first
    text = re.sub(
        r"\*\*\*(.+?)\*\*\*",
        lambda m: _to_unicode_style(m.group(1), "bold_italic"),
        text,
    )
    text = re.sub(
        r"___(.+?)___",
        lambda m: _to_unicode_style(m.group(1), "bold_italic"),
        text,
    )

    # 5. Convert **bold** and __bold__ to Unicode Sans-Serif Bold
    text = re.sub(
        r"\*\*(.+?)\*\*",
        lambda m: _to_unicode_style(m.group(1), "bold"),
        text,
    )
    text = re.sub(
        r"__(.+?)__",
        lambda m: _to_unicode_style(m.group(1), "bold"),
        text,
    )

    # 6. Convert //highlighted// to Unicode Bold, strictly excluding http:// and https://
    text = re.sub(
        r"(?<!:)//([^\s/][^/\n]*?[^\s/]|[^\s/])//",
        lambda m: _to_unicode_style(m.group(1), "bold"),
        text,
    )

    # 7. Convert *italic* and _italic_ to Unicode Sans-Serif Italic
    text = re.sub(
        r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)",
        lambda m: _to_unicode_style(m.group(1), "italic"),
        text,
    )
    text = re.sub(
        r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)",
        lambda m: _to_unicode_style(m.group(1), "italic"),
        text,
    )

    # 8. Convert Markdown bullet points (- item or * item) into clean bullet characters
    text = re.sub(r"^\s*[-*]\s+", "• ", text, flags=re.MULTILINE)

    # 9. Normalize excessive blank lines (max 2 consecutive newlines)
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


# ==============================================================================
# 4. CHUNKING ENGINE FOR UNLIMITED POST LENGTH (3,000 CHAR LINKEDIN LIMIT)
# ==============================================================================
def split_into_linkedin_chunks(text: str, max_chars: int = 2950) -> list[str]:
    """
    Splits posts longer than LinkedIn's 3,000-character limit cleanly along
    paragraph or sentence boundaries and appends (1/N), (2/N) markers.
    """
    text = text.strip()
    if len(text) <= 3000:
        return [text]

    # Reserve space for suffix like "\n\n(10/10)"
    effective_limit = max_chars - 12
    paragraphs = text.split("\n\n")
    raw_chunks = []
    current_chunk = ""

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        # If a single paragraph exceeds effective_limit, split by sentences
        if len(para) > effective_limit:
            sentences = re.split(r"(?<=[.!?])\s+", para)
            for sentence in sentences:
                if len(sentence) > effective_limit:
                    # Hard fallback split on word boundary if single sentence is massive
                    words = sentence.split(" ")
                    for word in words:
                        candidate = f"{current_chunk} {word}".strip()
                        if len(candidate) <= effective_limit:
                            current_chunk = candidate
                        else:
                            if current_chunk:
                                raw_chunks.append(current_chunk)
                            current_chunk = word
                else:
                    candidate = (
                        f"{current_chunk}\n\n{sentence}".strip()
                        if current_chunk
                        else sentence
                    )
                    if len(candidate) <= effective_limit:
                        current_chunk = candidate
                    else:
                        if current_chunk:
                            raw_chunks.append(current_chunk)
                        current_chunk = sentence
        else:
            candidate = (
                f"{current_chunk}\n\n{para}".strip() if current_chunk else para
            )
            if len(candidate) <= effective_limit:
                current_chunk = candidate
            else:
                if current_chunk:
                    raw_chunks.append(current_chunk)
                current_chunk = para

    if current_chunk:
        raw_chunks.append(current_chunk)

    total = len(raw_chunks)
    if total <= 1:
        return raw_chunks

    return [f"{chunk}\n\n({idx + 1}/{total})" for idx, chunk in enumerate(raw_chunks)]


# ==============================================================================
# 5. LINKEDIN OAUTH 2.0 & PUBLISHING FUNCTIONS
# ==============================================================================
def build_linkedin_auth_url() -> str:
    if "oauth_state" not in st.session_state:
        st.session_state["oauth_state"] = uuid.uuid4().hex

    params = {
        "response_type": "code",
        "client_id": LINKEDIN_CLIENT_ID,
        "redirect_uri": LINKEDIN_REDIRECT_URI,
        "state": st.session_state["oauth_state"],
        "scope": "openid profile w_member_social",
    }
    return f"{LINKEDIN_AUTH_URL}?{urlencode(params)}"


def handle_oauth_callback() -> None:
    """Detects ?code= in query_params, exchanges token, fetches profile, and reruns."""
    query_params = st.query_params
    if "error" in query_params:
        err_desc = query_params.get("error_description", query_params.get("error"))
        st.error(f"LinkedIn authorization failed: {err_desc}")
        st.query_params.clear()
        return

    if "code" not in query_params:
        return

    code = query_params["code"]

    try:
        # Exchange authorization code for access token
        token_payload = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": LINKEDIN_REDIRECT_URI,
            "client_id": LINKEDIN_CLIENT_ID,
            "client_secret": LINKEDIN_CLIENT_SECRET,
        }
        token_resp = requests.post(
            LINKEDIN_TOKEN_URL,
            data=token_payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=20,
        )

        if token_resp.status_code != 200:
            st.error(
                f"Token Exchange Error (HTTP {token_resp.status_code}): {token_resp.text}"
            )
            st.query_params.clear()
            return

        access_token = token_resp.json().get("access_token", "")
        if not access_token:
            st.error("LinkedIn returned an empty access token.")
            st.query_params.clear()
            return

        # Fetch user profile via OpenID Connect userinfo endpoint
        userinfo_resp = requests.get(
            LINKEDIN_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )

        if userinfo_resp.status_code != 200:
            st.error(
                f"Userinfo Fetch Error (HTTP {userinfo_resp.status_code}): {userinfo_resp.text}"
            )
            st.query_params.clear()
            return

        profile = userinfo_resp.json()
        sub = profile.get("sub")
        name = (
            profile.get("name")
            or f"{profile.get('given_name', '')} {profile.get('family_name', '')}".strip()
            or "LinkedIn Member"
        )

        if not sub:
            st.error("Could not retrieve LinkedIn member ID ('sub') from userinfo.")
            st.query_params.clear()
            return

        st.session_state["li_access_token"] = access_token
        st.session_state["li_person_urn"] = f"urn:li:person:{sub}"
        st.session_state["li_user_name"] = name

        st.query_params.clear()
        st.rerun()

    except requests.RequestException as exc:
        st.error(f"Network error during LinkedIn authentication: {exc}")
        st.query_params.clear()


def publish_to_linkedin(post_text: str) -> tuple[bool, str]:
    """Publishes formatted post (or sequential multi-part posts) via LinkedIn REST API."""
    access_token = st.session_state.get("li_access_token", "")
    author_urn = st.session_state.get("li_person_urn", "")

    if not access_token or not author_urn:
        return False, "Not connected to LinkedIn. Please connect your account first."

    # Always run formatter right before publishing to guarantee clean Unicode output
    clean_text = format_for_linkedin(post_text)
    if not clean_text:
        return False, "Post content cannot be empty."

    chunks = split_into_linkedin_chunks(clean_text, max_chars=2950)

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Linkedin-Version": LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    published_ids = []
    for idx, chunk in enumerate(chunks, start=1):
        payload = {
            "author": author_urn,
            "commentary": chunk,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }

        try:
            resp = requests.post(
                LINKEDIN_POSTS_URL,
                headers=headers,
                json=payload,
                timeout=25,
            )
            if resp.status_code not in (200, 201):
                return (
                    False,
                    f"Failed on part {idx}/{len(chunks)} — HTTP {resp.status_code}:\n{resp.text}",
                )
            post_id = resp.headers.get("x-restli-id", "Published")
            published_ids.append(post_id)
        except requests.RequestException as exc:
            return False, f"Network error on part {idx}/{len(chunks)}: {exc}"

    if len(chunks) == 1:
        return True, "Successfully published to LinkedIn!"
    return True, f"Successfully published all {len(chunks)} sequential posts to LinkedIn!"


# ==============================================================================
# 6. GROQ AI LINKEDIN CONTENT GENERATOR
# ==============================================================================
SYSTEM_PROMPT = """You are an elite LinkedIn SEO copywriter and inbound lead-generation strategist.
Write high-performing, authoritative LinkedIn posts engineered to maximize dwell time, search discoverability, and inbound DMs/comments.

Follow this exact structure:
1. **2-Line Keyword-Rich Hook:** Open with two punchy, high-contrast lines containing the core industry keywords. Create an immediate curiosity gap or bold contrarian insight so readers click "...see more".
2. **Scannable Practical Insights:** Deliver actionable, high-signal takeaways using short 1-2 sentence paragraphs and clean bullet points (`- `). Use **bold** sparingly to highlight key frameworks, numbers, or takeaways. Avoid corporate fluff or generic clichés.
3. **Low-Friction CTA:** End with a specific, easy-to-answer question or prompt that invites comments or inbound DMs without sounding pushy.
4. **3–5 Targeted Hashtags:** Place 3 to 5 relevant, niche + broad LinkedIn SEO hashtags on the final line.

Output ONLY the post copy itself—no preamble, no explanations, and no meta-commentary."""


def generate_linkedin_post(topic: str) -> str:
    client = Groq(api_key=GROQ_API_KEY)
    completion = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Write a high-converting LinkedIn post about: {topic}"},
        ],
        temperature=0.7,
        max_tokens=2048,
    )
    raw_output = completion.choices[0].message.content or ""
    return format_for_linkedin(raw_output)


# ==============================================================================
# 7. MAIN APPLICATION UI
# ==============================================================================
def main() -> None:
    # Ensure developer secrets exist before rendering app
    missing_keys = validate_server_config()
    if missing_keys:
        st.error(
            f"Server configuration incomplete. Missing Streamlit Secrets: {', '.join(missing_keys)}"
        )
        st.stop()

    # Handle OAuth redirect if ?code= is present
    handle_oauth_callback()

    st.title("💼 LinkedIn Post Agent")

    # --------------------------------------------------------------------------
    # TOP CONNECTION BAR
    # --------------------------------------------------------------------------
    is_connected = bool(st.session_state.get("li_access_token"))

    if not is_connected:
        auth_url = build_linkedin_auth_url()
        st.link_button(
            "Connect LinkedIn (Sign in with Google)",
            url=auth_url,
            type="primary",
            use_container_width=True,
        )
        st.caption(
            "Tip: On LinkedIn's login screen, you can click **Sign in with Google** for one-click access."
        )
    else:
        user_name = st.session_state.get("li_user_name", "LinkedIn User")
        col1, col2 = st.columns([4, 1], vertical_alignment="center")
        with col1:
            st.success(f"Connected to LinkedIn as **{user_name}**")
        with col2:
            if st.button("Disconnect", use_container_width=True):
                for key in ["li_access_token", "li_person_urn", "li_user_name", "oauth_state"]:
                    st.session_state.pop(key, None)
                st.rerun()

    st.divider()

    # --------------------------------------------------------------------------
    # TOPIC INPUT & GENERATION
    # --------------------------------------------------------------------------
    topic = st.text_input(
        "Enter your topic",
        placeholder="e.g., 5 AI automation workflows saving B2B founders 10 hours a week",
    )

    if st.button("Generate LinkedIn post", type="primary", use_container_width=True):
        if not topic.strip():
            st.warning("Please enter a topic first.")
        else:
            with st.spinner("Crafting your LinkedIn post..."):
                try:
                    formatted_draft = generate_linkedin_post(topic.strip())
                    st.session_state["draft_post"] = formatted_draft
                except Exception as exc:
                    st.error(f"Groq Generation Error: {exc}")

    # --------------------------------------------------------------------------
    # EDITABLE DRAFT PREVIEW & ONE-CLICK PUBLISHING
    # --------------------------------------------------------------------------
    if "draft_post" in st.session_state and st.session_state["draft_post"]:
        st.subheader("Review & Edit Draft")

        edited_post = st.text_area(
            label="Post Editor",
            value=st.session_state["draft_post"],
            height=340,
            label_visibility="collapsed",
        )
        st.session_state["draft_post"] = edited_post

        # Live character counter & split indicator
        char_count = len(edited_post)
        chunks_preview = split_into_linkedin_chunks(format_for_linkedin(edited_post))
        num_posts = len(chunks_preview)

        if num_posts == 1:
            counter_text = f"{char_count:,} / 3,000 characters (Publishes as 1 post)"
        else:
            counter_text = (
                f"{char_count:,} characters — Automatically splits into {num_posts} sequential posts"
            )

        st.markdown(f"<div class='char-counter'>{counter_text}</div>", unsafe_allow_html=True)

        if st.button(
            "Publish to LinkedIn",
            type="primary",
            use_container_width=True,
            disabled=not is_connected,
        ):
            with st.spinner("Publishing to LinkedIn..."):
                success, message = publish_to_linkedin(edited_post)
                if success:
                    st.success(message)
                else:
                    st.error(message)

        if not is_connected:
            st.caption("Connect your LinkedIn account above to enable one-click publishing.")


if __name__ == "__main__":
    main()
