"""
Ticket system constants and default messages.
"""

# =============================================================================
# Default Panel Message
# =============================================================================

DEFAULT_PANEL_MESSAGE = """{embed}$v{author: Server Support && {guild.icon}}$v{description: Choose an option from the buttons below to open a ticket.
Please make sure to have everything ready before opening a ticket.}"""


# =============================================================================
# Default Ticket Messages (for options)
# =============================================================================

DEFAULT_GREETING_MESSAGE = """{embed}$v{author: Ticket Created && {guild.icon}}$v{description: Thanks for opening a ticket. Please describe your issue and/or question in detail and wait for a response.}$v{field: Case: && -# #{ticket.case} && inline}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Panel: && -# {ticket.panel.name} && inline}"""

DEFAULT_CLOSE_MESSAGE = """{embed}$v{author: Ticket Closed && {guild.icon}}$v{description: This ticket has been closed.}$v{field: Closer: && -# {ticket.closer.name} && inline}$v{field: Reason: && -# {ticket.reason.closed} && inline}"""

DEFAULT_REOPEN_MESSAGE = """{embed}$v{author: Ticket Reopened && {guild.icon}}$v{description: This ticket has been reopened.}$v{field: By: && -# {ticket.reopener.name} && inline}$v{field: Reason: && -# {ticket.reason.reopened} && inline}"""

DEFAULT_CLAIM_MESSAGE = """{embed}$v{author: Ticket Claimed && {guild.icon}}$v{description: This ticket has been claimed by a staff member.}$v{field: Claimer: && -# {ticket.claimer.name} && inline}$v{field: Reason: && -# {ticket.reason.claimed} && inline}"""

DEFAULT_AUTOCLOSE_MESSAGE = """{embed}$v{author: Ticket Closed Automatically && {guild.icon}}$v{description: This ticket has been closed automatically due to inactivity.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Auto Close After: && -# {ticket.option.auto_close_after.human} && inline}$v{field: Closed At: && -# {ticket.closed_at} && inline}"""

DEFAULT_AUTODELETE_MESSAGE = """{embed}$v{author: Ticket Scheduled For Deletion && {guild.icon}}$v{description: This ticket will be deleted if it stays closed.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Deletes In: && -# {ticket.auto_delete_after_close.human} && inline}"""

DEFAULT_INACTIVITY_MESSAGE = """{embed}$v{author: Awaiting Your Response && {guild.icon}}$v{description: We haven't heard from you in a while. Send a message to continue this ticket, otherwise it will be closed for inactivity.}$v{field: Creator: && -# {ticket.author.name} && inline}$v{field: Last Message: && -# {ticket.last_author_message_at} && inline}"""

DEFAULT_MOVE_MESSAGE = """{embed}$v{author: Ticket Moved && {guild.icon}}$v{description: This ticket has been moved.}$v{field: Panel: && -# {ticket.panel.name} && inline}$v{field: Option: && -# {ticket.opened_label} && inline}"""

DEFAULT_REQUIRE_ROLES_MESSAGE = """{embed}$v{author: Missing Roles && {guild.icon}}$v{description: You don't have the required roles to open a ticket.}$v{field: Required Roles: && -# {ticket.option.required_roles.mentions} && inline}$v{field: Match: && -# {ticket.option.required_roles.mode} && inline}"""

DEFAULT_UNCLAIM_MESSAGE = """{embed}$v{author: Ticket Unclaimed && {guild.icon}}$v{description: This ticket is no longer claimed.}$v{field: By: && -# {staff.name} && inline}"""

DEFAULT_CLOSE_REQUEST_MESSAGE = """{embed}$v{author: Can We Close This Ticket? && {guild.icon}}$v{description: {ticket.requester.mention} asked to close this ticket. Press Close if you're all set, or Keep Open if you still need help.}$v{field: Reason: && -# {ticket.reason.requested} && inline}$v{field: Closes: && -# {ticket.closes_at} && inline}"""

# /ticket closerequest [time]: bleed allows 10m to 30d
CLOSE_REQUEST_MIN_SECONDS = 10 * 60
TIMER_MAX_SECONDS = 30 * 86400


# =============================================================================
# Button Labels and Emojis (defaults)
# :inbox_tray: :lock: :no_entry: :unlock:
# =============================================================================

DEFAULT_BUTTON_CLAIM = {"label": "Claim", "emoji": "📥", "style": "secondary"}

DEFAULT_BUTTON_CLOSE = {"label": "Close", "emoji": "🔒", "style": "secondary"}

DEFAULT_BUTTON_DELETE = {"label": "Delete", "emoji": "⛔", "style": "secondary"}

DEFAULT_BUTTON_REOPEN = {"label": "Reopen", "emoji": "🔓", "style": "secondary"}

DEFAULT_BUTTON_KEEP_OPEN = {"label": "Keep Open", "emoji": "🔓", "style": "secondary"}


# =============================================================================
# Channel Naming Formats
# =============================================================================

NAMING_FORMATS = {
    "case": "ticket-{ticket.id}",
    "username": "ticket-{user.name}",
    "display": "ticket-{user.display_name}",
}


# =============================================================================
# Style Mappings
# =============================================================================

BUTTON_STYLES = {
    "blurple": "primary",
    "primary": "primary",
    "grey": "secondary",
    "gray": "secondary",
    "secondary": "secondary",
    "green": "success",
    "success": "success",
    "red": "danger",
    "danger": "danger",
}


# =============================================================================
# Limits
# =============================================================================

MAX_ACTIVE_OPTIONS = 10  # options in the panel's current mode
MAX_STANDBY_OPTIONS = 10  # options saved for the other mode

# bleed's per-option "Ticket Permissions": extra channel permissions for members, support or trainees
TICKET_PERMISSIONS = {
    "embed_links": "Embed Links",
    "attach_files": "Attach Files",
    "add_reactions": "Add Reactions",
    "use_external_emojis": "Use Emoji",
    "use_external_stickers": "Use Stickers",
    "send_voice_messages": "Send Voice Messages",
}
# =============================================================================
# Message Types (for option_messages.py dropdown)
# =============================================================================

MESSAGE_TYPES = [
    # bleed's "Select a Message Editor..." list, alphabetical
    ("autoclose", "Auto-Close", "Edit the auto-close message and timer"),
    ("autodelete", "Auto-Delete", "Edit the auto-delete message and timer"),
    ("claim", "Claim", "Edit the claim message"),
    ("close", "Close", "Edit the close message and DM"),
    ("closerequest", "Close Request", "Edit the close request message"),
    ("greeting", "Greeting", "Edit the opening message and DM"),
    ("inactivity", "Inactivity", "Edit the inactivity message and timer"),
    ("move", "Move", "Edit the move message"),
    ("reqroles", "Required Roles", "Edit the required roles denial message"),
    ("reopen", "Reopen", "Edit the reopen message and DM"),
]
