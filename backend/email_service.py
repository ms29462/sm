import resend
import os
import html as html_module
from datetime import datetime

resend.api_key = os.environ.get("RESEND_API_KEY", "")

FROM_EMAIL = "Soccer Match <noreply@soccer-match.org>"
PLATFORM_URL = "https://www.soccermatch.app"

def get_base_template(content: str, title: str = "Soccer Match") -> str:
    return f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{title}</title>
</head>
<body style="margin:0;padding:0;background-color:#0a0a0a;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;">
  <table width="100%" cellpadding="0" cellspacing="0" style="background-color:#0a0a0a;padding:40px 20px;">
    <tr>
      <td align="center">
        <table width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;">
          <!-- Header -->
          <tr>
            <td style="padding:30px;text-align:center;border-bottom:1px solid #222;">
              <img src="https://www.soccermatch.app/logo.png" alt="Soccer Match" height="40" style="height:40px;" />
            </td>
          </tr>
          <!-- Content -->
          <tr>
            <td style="background-color:#111;border:1px solid #222;border-top:none;padding:40px 30px;">
              {content}
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td style="padding:24px;text-align:center;">
              <p style="color:#555;font-size:12px;margin:0;">© 2026 Soccer Match Inc. — Montréal, Québec, Canada</p>
              <p style="color:#555;font-size:12px;margin:8px 0 0;">
                <a href="https://www.soccermatch.app/privacy-policy" style="color:#555;text-decoration:none;">Privacy Policy</a> · 
                <a href="mailto:contact@soccermatch.app" style="color:#555;text-decoration:none;">Contact</a>
              </p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""

async def send_email(to: str, subject: str, html: str):
    try:
        resend.Emails.send({
            "from": FROM_EMAIL,
            "to": to,
            "subject": subject,
            "html": html,
        })
        return True
    except Exception as e:
        print(f"Email error: {e}")
        return False

async def send_player_welcome(email: str, name: str, verification_link: str = None):
    verify_block = ""
    if verification_link:
        verify_block = f'''
      <div style="margin-top:24px;padding:16px;background:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 8px;">Verify Your Email — Earn +1 Credit</p>
        <p style="color:#ccc;font-size:13px;margin:0 0 12px;">Click below to verify your email and receive your first free credit.</p>
        <a href="{verification_link}" style="background:#c8f135;color:#000;font-weight:700;font-size:13px;padding:10px 20px;border-radius:4px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Verify My Email</a>
      </div>'''
    
    body = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Welcome to Soccer Match</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        Your Soccer Match account has been created. Complete your profile to become visible to clubs, federations, universities and agents worldwide.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/player/profile" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Complete My Profile</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;line-height:1.6;margin:0;">Required for visibility: Profile photo, position, nationality, competition level and highlight video.</p>
      {verify_block}
    """
    await send_email(email, "Welcome to Soccer Match 🎯", get_base_template(body, "Welcome to Soccer Match"))


async def send_org_application_received(email: str, name: str, org_type: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Application Received</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        Thank you for registering your {org_type} on Soccer Match. Your application has been successfully submitted and is currently under review.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Current Status</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0;">Pending Review</p>
      </div>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 8px;">A member of our team will contact you within <strong style="color:#fff;">48 hours</strong> to:</p>
      <ul style="color:#ccc;font-size:14px;line-height:1.8;margin:0 0 24px;padding-left:20px;">
        <li>Verify your {org_type}</li>
        <li>Understand your recruitment needs</li>
        <li>Present the platform</li>
        <li>Determine the most appropriate subscription plan</li>
      </ul>
      <p style="color:#555;font-size:13px;">Questions? Contact us at <a href="mailto:contact@soccermatch.app" style="color:#c8f135;">contact@soccermatch.app</a></p>
    """
    await send_email(email, f"Your {org_type} Application — Soccer Match", get_base_template(content))

async def send_org_approved(email: str, name: str, org_type: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Application Approved ✓</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        Great news! Your {org_type} application has been approved. You now have full access to Soccer Match's recruitment and scouting ecosystem.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/login" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Access Platform</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"Your {org_type} is Approved — Soccer Match", get_base_template(content))

async def send_analyst_invitation(email: str, name: str, activation_link: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">You've Been Invited</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        You have been invited to join Soccer Match as a <strong style="color:#fff;">Certified Analyst</strong>. Click the button below to activate your account and set your password.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #a78bfa;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#a78bfa;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Your Badge</p>
        <p style="color:#fff;font-size:15px;font-weight:700;margin:0;">⭐ Soccer Match Certified Analyst</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{activation_link}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Activate My Account</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">This link expires in 7 days. If you did not expect this invitation, please ignore this email.</p>
    """
    await send_email(email, "You've Been Invited as a Soccer Match Certified Analyst", get_base_template(content))

async def send_application_status_update(email: str, player_name: str, status: str, opportunity_title: str = ""):
    status_map = {
        "interested": ("You've Been Shortlisted 🎯", "#c8f135", "An organization has marked you as interested and added you to their recruitment pipeline."),
        "rejected": ("Application Update", "#ef4444", "After careful review, the organization has decided not to move forward with your application at this time."),
        "under_review": ("Application Under Review", "#f59e0b", "Your application is currently being reviewed by the organization."),
    }
    subject_text, color, message = status_map.get(status, ("Application Update", "#c8f135", "Your application status has been updated."))
    content = f"""
      <h1 style="color:{color};font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">{subject_text}</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {player_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">{message}</p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/player/applications" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View My Applications</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"{subject_text} — Soccer Match", get_base_template(content))
async def send_chat_request_received(email: str, player_name: str, org_name: str, org_role: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Chat Request</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {player_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{org_name}</strong> ({org_role}) has sent you a chat request on Soccer Match. Log in to review and respond.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View Chat Request</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, "New chat request on SoccerMatch", get_base_template(content, "New Chat Request"))


async def send_chat_request_accepted(email: str, org_name: str, player_name: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Chat Request Accepted ✓</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {org_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{player_name}</strong> has accepted your chat request. You can now start a conversation on Soccer Match.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Open Chat</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, "Your chat request was accepted — Soccer Match", get_base_template(content, "Chat Request Accepted"))


async def send_chat_request_declined(email: str, org_name: str, player_name: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Chat Request Update</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {org_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{player_name}</strong> has declined your chat request on Soccer Match.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Browse Players</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, "Chat request update — Soccer Match", get_base_template(content, "Chat Request Update"))


async def send_new_chat_message(email: str, recipient_name: str, sender_name: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Message</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {recipient_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        You have a new message from <strong style="color:#fff;">{sender_name}</strong> on Soccer Match.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Read Message</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, "New message on SoccerMatch", get_base_template(content, "New Message"))


async def send_admin_new_chat_request(email: str, org_name: str, org_role: str, player_name: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Chat Request</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{org_name}</strong> ({org_role}) has sent a chat request to <strong style="color:#fff;">{player_name}</strong>.
        You will need to create the chat room once the player accepts.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/admin" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View Admin Panel</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"New chat request — {org_name} → {player_name}", get_base_template(content, "New Chat Request"))


async def send_admin_chat_request_accepted(email: str, player_name: str, org_name: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Chat Request Accepted — Action Required</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{player_name}</strong> has accepted the chat request from <strong style="color:#fff;">{org_name}</strong>.
        Please create the chat room so they can start their conversation.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/admin" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Create Chat Room</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"Action required: create chat room — {player_name} & {org_name}", get_base_template(content, "Chat Request Accepted"))


async def send_new_application_received(email: str, org_name: str, player_name: str, position: str, league_level: str):
    label = f"{position} — {league_level}" if position and league_level else (position or league_level or "Your opportunity")
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Application Received</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {org_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        <strong style="color:#fff;">{player_name}</strong> has just applied to your opportunity on Soccer Match.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Opportunity</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0;">{label}</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Review Application</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, f"New application from {player_name} — Soccer Match", get_base_template(content, "New Application"))


async def send_unviewed_applications_digest(email: str, org_name: str, count: int):
    label = f"{count} unreviewed application{'s' if count != 1 else ''}"
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Pending Applications</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {org_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        You have <strong style="color:#fff;">{label}</strong> waiting for your attention on Soccer Match.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#ccc;font-size:14px;margin:0;">Reviewing applications promptly improves your chances of securing the right player before other clubs do.</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Review Applications</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, f"You have {label} — Soccer Match", get_base_template(content, "Pending Applications"))


async def send_opportunity_published(email: str, org_name: str, position: str, league_level: str):
    label = f"{position} — {league_level}" if position and league_level else (position or league_level or "Your opportunity")
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Opportunity Published ✓</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {org_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        Your opportunity has been reviewed and is now live on Soccer Match. Players matching your criteria will be able to discover and apply to it.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Published Opportunity</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0;">{label}</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View My Opportunities</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, f"Your opportunity is now live — Soccer Match", get_base_template(content, "Opportunity Published"))


async def send_unread_messages_reminder(email: str, recipient_name: str, unread_count: int, sender_name: str):
    msg_label = f"{unread_count} unread message{'s' if unread_count > 1 else ''}"
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">You have unread messages</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {recipient_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        You have <strong style="color:#fff;">{msg_label}</strong> from <strong style="color:#fff;">{sender_name}</strong> waiting for you on Soccer Match.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Read Messages</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this email because you have an account on Soccer Match. To manage your email preferences, visit your account settings.</p>
    """
    await send_email(email, f"You have {msg_label} on SoccerMatch", get_base_template(content, "Unread Messages"))


async def send_password_reset(email: str, reset_link: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Password Reset</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        You requested a password reset for your Soccer Match account. Click the button below to set a new password.
        This link expires in <strong style="color:#fff;">1 hour</strong>.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{reset_link}" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Reset My Password</a>
          </td>
        </tr>
      </table>
      <p style="color:#888;font-size:13px;margin:0 0 8px;">Or copy this link into your browser:</p>
      <p style="color:#555;font-size:12px;word-break:break-all;margin:0 0 24px;">{reset_link}</p>
      <p style="color:#555;font-size:13px;">If you did not request a password reset, you can safely ignore this email — your password will not change.</p>
    """
    await send_email(email, "Reset your Soccer Match password", get_base_template(content, "Password Reset"))


async def send_credit_purchase_confirmation(email: str, name: str, credits: int, pack_name: str, amount: str):
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Payment Confirmed ✓</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        Your payment of <strong style="color:#fff;">{amount}</strong> has been confirmed. Your credits have been added to your account.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Credits Added</p>
        <p style="color:#fff;font-size:28px;font-weight:700;margin:0;">+{credits} credits</p>
        <p style="color:#999;font-size:13px;margin:4px 0 0;">{pack_name}</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/player/credits" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View My Credits</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">Questions? Contact us at <a href="mailto:contact@soccermatch.ca" style="color:#c8f135;">contact@soccermatch.ca</a></p>
    """
    await send_email(email, f"Payment Confirmed - {pack_name} — Soccer Match", get_base_template(content))

async def send_new_opportunity_match(email: str, player_name: str, position: str, league_level: str, org_name: str, opp_id: str):
    label = f"{position} — {league_level}" if position and league_level else (position or league_level or "New opportunity")
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Opportunity Match</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {player_name},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 24px;">
        A new opportunity matching your level has just been published on Soccer Match. Be among the first to apply!
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">Opportunity</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0 0 4px;">{label}</p>
        <p style="color:#999;font-size:13px;margin:0;">Posted by {org_name}</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/player/opportunities" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View Opportunities</a>
          </td>
        </tr>
      </table>
      <p style="color:#555;font-size:13px;">You are receiving this because your playing level matches this opportunity. Update your preferences in your profile settings.</p>
    """
    await send_email(email, f"New opportunity match: {label} — Soccer Match", get_base_template(content, "New Opportunity Match"))


async def send_admin_new_user_pending(email: str, user_name: str, user_role: str):
    role_label = user_role.replace("_", " ").title()
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Pending User</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">A new user has registered and is awaiting review.</p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 4px;">User Details</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0 0 4px;">{user_name}</p>
        <p style="color:#999;font-size:13px;margin:0;">Role: {role_label}</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/admin/dashboard" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Review in Admin Panel</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"New Pending User: {user_name} ({role_label}) — Soccer Match", get_base_template(content))


async def send_admin_new_opportunity(email: str, org_name: str, org_role: str, position: str, league_level: str):
    role_label = org_role.replace("_", " ").title()
    content = f"""
      <h1 style="color:#c8f135;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">New Opportunity Pending Review</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">A new opportunity has been submitted and is awaiting your review.</p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #c8f135;padding:16px 20px;margin:0 0 24px;border-radius:4px;">
        <p style="color:#c8f135;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 8px;">Opportunity Details</p>
        <p style="color:#fff;font-size:16px;font-weight:700;margin:0 0 4px;">{position or "—"}</p>
        <p style="color:#999;font-size:13px;margin:0 0 4px;">Level: {league_level or "—"}</p>
        <p style="color:#999;font-size:13px;margin:0;">Submitted by: {org_name} ({role_label})</p>
      </div>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/admin/dashboard" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">Review in Admin Panel</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, f"New Opportunity Pending: {org_name} — Soccer Match", get_base_template(content, "New Opportunity"))


REJECTION_REASON_LABELS = {
    "position_not_needed": "We are not recruiting for your position right now",
    "squad_complete": "Our squad is complete in this position",
    "age_mismatch": "Your age group doesn't match this opportunity",
    "level_mismatch": "Your level doesn't match what we need right now",
    "physical_mismatch": "Your physical profile doesn't match the role",
    "foot_mismatch": "Preferred foot doesn't match the need",
    "eligibility": "Eligibility requirement not met (e.g. passport or work permit)",
    "insufficient_video": "Not enough video to assess your profile",
    "incomplete_profile": "Some profile information is missing",
    "availability_location": "Availability or location doesn't match",
    "opportunity_closed": "This opportunity has been filled or closed",
}

REJECTION_TIP_LABELS = {
    "add_video": "Add a longer or higher-quality video",
    "complete_profile": "Complete your profile (position, foot, height, stats)",
    "keep_updated": "Keep your profile up to date",
    "apply_others": "Apply to other opportunities that fit your profile",
}


async def send_rejection_with_feedback(
    email: str,
    player_name: str,
    opportunity_title: str,
    org_name: str,
    org_is_anonymous: bool,
    reasons: list,
    other_text: str,
    tips: list,
    message: str,
):
    display_org = "The organization" if org_is_anonymous else html_module.escape(org_name)
    safe_opp = html_module.escape(opportunity_title)

    reasons_html = ""
    for r in reasons:
        if r == "other" and other_text:
            label = html_module.escape(other_text)
        else:
            label = html_module.escape(REJECTION_REASON_LABELS.get(r, r))
        reasons_html += f'<li style="color:#ccc;font-size:14px;margin:0 0 6px;">{label}</li>'

    tips_html = ""
    if tips:
        tips_items = "".join(
            f'<li style="color:#ccc;font-size:14px;margin:0 0 6px;">{html_module.escape(REJECTION_TIP_LABELS.get(t, t))}</li>'
            for t in tips
        )
        tips_html = f"""
      <p style="color:#aaa;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:16px 0 8px;">Suggestions to improve your chances</p>
      <ul style="margin:0;padding:0 0 0 20px;">{tips_items}</ul>
        """

    message_html = ""
    if message:
        safe_msg = html_module.escape(message)
        message_html = f"""
      <p style="color:#aaa;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:16px 0 8px;">Message from the organization</p>
      <p style="color:#ccc;font-size:14px;font-style:italic;border-left:3px solid #c8f135;padding-left:12px;margin:0;">"{safe_msg}"</p>
        """

    content = f"""
      <h1 style="color:#ef4444;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Application Update</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {html_module.escape(player_name)},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">
        {display_org} has reviewed your application for <strong style="color:#fff;">{safe_opp}</strong> and has decided not to move forward at this time.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #ef4444;padding:16px 20px;margin:0 0 16px;border-radius:4px;">
        <p style="color:#ef4444;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 10px;">Reasons</p>
        <ul style="margin:0;padding:0 0 0 20px;">{reasons_html}</ul>
        {tips_html}
        {message_html}
      </div>
      <p style="color:#666;font-size:12px;line-height:1.6;margin:0 0 16px;">
        Submitting an application does not guarantee a trial or a contract. All selection decisions are made by the organization.
      </p>
      <table cellpadding="0" cellspacing="0" style="margin:0 0 24px;">
        <tr>
          <td style="background-color:#c8f135;border-radius:4px;padding:14px 28px;">
            <a href="{PLATFORM_URL}/player/applications" style="color:#000;font-weight:700;font-size:14px;text-decoration:none;text-transform:uppercase;letter-spacing:1px;">View My Applications</a>
          </td>
        </tr>
      </table>
    """
    await send_email(email, "Application Update — Soccer Match", get_base_template(content, "Application Update"))


REGISTRATION_REJECTION_LABELS = {
    "incomplete_profile":  "Profile information is incomplete",
    "missing_video":       "No highlight video was provided",
    "invalid_video":       "Highlight video link is invalid or not accessible",
    "not_football":        "Profile does not appear to be football-related",
    "fake_profile":        "Profile contains incorrect or unverifiable information",
    "duplicate_account":   "Duplicate account detected",
    "quality_too_low":     "Video quality is insufficient to review the profile",
    "criteria_not_met":    "Profile does not meet our current platform criteria",
    "age_underage":        "Player does not meet the minimum age requirement",
    "spam_bot":            "Profile has been flagged as spam",
}


async def send_player_registration_rejection(
    email: str,
    player_name: str,
    reasons: list,
    message: str = None,
):
    reasons_html = "".join(
        f'<li style="color:#ccc;font-size:14px;margin:0 0 6px;">{html_module.escape(REGISTRATION_REJECTION_LABELS.get(r, r))}</li>'
        for r in reasons
    )
    message_html = ""
    if message:
        safe_msg = html_module.escape(message)
        message_html = f"""
      <p style="color:#aaa;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:16px 0 8px;">Note from the team</p>
      <p style="color:#ccc;font-size:14px;font-style:italic;border-left:3px solid #c8f135;padding-left:12px;margin:0;">"{safe_msg}"</p>
        """

    content = f"""
      <h1 style="color:#ef4444;font-size:24px;margin:0 0 16px;font-family:Georgia,serif;text-transform:uppercase;">Registration Update</h1>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">Hi {html_module.escape(player_name)},</p>
      <p style="color:#ccc;font-size:15px;line-height:1.6;margin:0 0 16px;">
        Thank you for registering on Soccer Match. After reviewing your profile, we are unable to approve your account at this time.
      </p>
      <div style="background-color:#1a1a1a;border:1px solid #333;border-left:3px solid #ef4444;padding:16px 20px;margin:0 0 16px;border-radius:4px;">
        <p style="color:#ef4444;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:1px;margin:0 0 10px;">Reasons</p>
        <ul style="margin:0;padding:0 0 0 20px;">{reasons_html}</ul>
        {message_html}
      </div>
      <p style="color:#ccc;font-size:14px;line-height:1.6;margin:0 0 16px;">
        If you believe this was a mistake or if you have updated your information, you are welcome to contact us at <a href="mailto:contact@soccermatch.ca" style="color:#c8f135;">contact@soccermatch.ca</a>.
      </p>
      <p style="color:#666;font-size:12px;line-height:1.6;margin:0;">
        The Soccer Match Team
      </p>
    """
    await send_email(email, "Registration Update — Soccer Match", get_base_template(content, "Registration Update"))
