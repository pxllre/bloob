import asyncio
import logging
import random
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
import embeds.embed as embeds
from commands.fun.economy._level import RAID_LEVEL, ROB_LEVEL, get_level, needs_level_text
from discord import app_commands
from discord.ext import commands
from utils import slash
from utils.setup import emote, hybrid

log = logging.getLogger(__name__)

NO_PING = discord.AllowedMentions.none()


def card(
    title: str,
    *blocks: str,
    who: discord.abc.User | None = None,
    top: str | None = None,
    footer: str | None = None,
    row: discord.ui.ActionRow | None = None,
    small: bool = False,
) -> discord.ui.Container:
    """A colourless card: heading (with the person's name and picture when given), text blocks split by separators."""
    head = f"{'###' if small else '##'} {title}"
    children: list[discord.ui.Item] = []
    if top:
        children.append(discord.ui.TextDisplay(top))
    if who:
        children.append(
            discord.ui.Section(
                discord.ui.TextDisplay(f"{head}\n-# {who.name}"),
                accessory=discord.ui.Thumbnail(who.display_avatar.url),
            )
        )
    else:
        children.append(discord.ui.TextDisplay(head))
    for text in blocks:
        children.append(discord.ui.Separator())
        children.append(discord.ui.TextDisplay(text))
    if footer:
        children.append(discord.ui.TextDisplay(f"-# {footer}"))
    if row is not None:
        children.append(discord.ui.Separator())
        children.append(row)
    return discord.ui.Container(*children)


def card_view(*args: Any, **kwargs: Any) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView()
    view.add_item(card(*args, **kwargs))
    return view


def make_button(label: str, style: discord.ButtonStyle, callback) -> discord.ui.Button:
    button = discord.ui.Button(label=label, style=style)
    button.callback = callback
    return button


class SessionView(discord.ui.LayoutView):
    """A card with buttons; `show` redraws the card around the same buttons."""

    def __init__(self, session: Any, timeout: float, *buttons: discord.ui.Button):
        super().__init__(timeout=timeout)
        self.session = session
        self.row = discord.ui.ActionRow(*buttons)

    def show(self, title: str, *blocks: str, **kwargs: Any) -> "SessionView":
        self.clear_items()
        self.add_item(card(title, *blocks, row=self.row, **kwargs))
        return self


CRIME_DATA: dict[str, dict[str, Any]] = {
    "shoplift": {
        "title": "SHOPLIFT",
        "label": "shoplift",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.85,
        "min_payout": 1200,
        "max_payout": 4500,
        "success_scenarios": [
            "Shoved a handful of energy drinks and candy into your jacket and slipped out the back door with {coins} coins.",
            "Distracted the cashier with a fake coupon and sprinted out with {coins} coins worth of electronics.",
            "Swapped your beat-up sneakers for fresh designer kicks in the fitting room and looted {coins} coins from the display register.",
            "Stuffed expensive skincare serums into your sleeves and walked past security without a beep, pocketing {coins} coins.",
            "Cracked open an unattended cash drawer behind the electronics counter and made off with {coins} coins.",
        ],
        "fail_scenarios": [
            "Forgot to peel off the security tag and the alarm sounded like an air raid siren.",
            "Tripped over a wet floor sign while running out and landed face-first into a pyramid of soup cans.",
            "The store manager was an Olympic sprinter. You didn't even make it past the parking lot.",
            "Accidentally tried to shoplift right in front of three off-duty police officers buying donuts.",
        ],
        "ephemeral_success": [
            "Clean heist! You walked out with **{coins}** coins worth of loot.",
            "Five-finger discount! You bagged **{coins}** coins undetected.",
            "Slick theft! You pocketed **{coins}** coins from the shelves.",
        ],
        "ephemeral_fail": [
            "Loss prevention tackled you into the greeting cards! You escaped with **0** coins.",
            "The alarm blared and you dropped everything! You fled empty-handed with **0** coins.",
            "Security escorted you off the premises! You walked away with **0** coins.",
        ],
    },
    "vandalism": {
        "title": "VANDALISM",
        "label": "vandalism",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.80,
        "min_payout": 1500,
        "max_payout": 6500,
        "success_scenarios": [
            "Tagged the police station with neon graffiti and found {coins} dropped coins.",
            "Smashed a vending machine behind 7-Eleven and looted {coins} coins.",
            "Keyed the mayor's Cybertruck and pocketed {coins} coins from the glovebox.",
            "Spray-painted a golden mustache on the bank statue and escaped with {coins} coins.",
            "Broke all the windows at City Hall and scavenged {coins} coins from the lawn.",
        ],
        "fail_scenarios": [
            "Accidentally sprayed spray-paint directly into your own eyes and ran into a lamp post.",
            "Dropped your spray can, tripped over a curb, and got chased down by an angry mall cop.",
            "Got caught on a 4K Ring doorbell camera while trying to egg the local courthouse.",
            "Got stuck on a fence trying to escape security and hung upside down until morning.",
        ],
        "ephemeral_success": [
            "Clean getaway! You pocketed **{coins}** coins and left your mark on the city.",
            "The streets know your name! You bagged **{coins}** coins from vandalism.",
            "Smooth vandal! You made off with **{coins}** coins before cops even noticed.",
        ],
        "ephemeral_fail": [
            "Security caught you mid-spray! You scrambled away with **0** coins.",
            "You sprayed yourself in the face and fled empty-handed with **0** coins!",
            "A security guard tackled you into a bush! You earned **0** coins.",
        ],
    },
    "pickpocket": {
        "title": "PICKPOCKET",
        "label": "pickpocket",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.75,
        "min_payout": 3500,
        "max_payout": 9500,
        "success_scenarios": [
            "Bumped into a clueless tourist on the subway and lifted a leather wallet containing {coins} coins.",
            "Unzipped a hypebeast's designer backpack in a crowded train and extracted {coins} coins.",
            "Slipped a gold Rolex off an unsuspecting businessman's wrist and pawned it for {coins} coins.",
            "Pretended to ask for directions while smoothly relieving a stranger of {coins} coins.",
            "Reached into a sleeping commuter's coat and discreetly grabbed {coins} coins.",
        ],
        "fail_scenarios": [
            "You reached into someone's pocket, but they were carrying an open mousetrap.",
            "Grabbed a wallet tied to an elastic band that snapped back and slapped you in the face.",
            "The target caught your hand in their pocket and stared into your soul until you apologized.",
            "Your fingers got stuck in the target's tight skinny jeans and they dragged you three blocks.",
        ],
        "ephemeral_success": [
            "Light fingers! You lifted **{coins}** coins without a whisper.",
            "Smooth swipe! You walked away with **{coins}** coins from their pocket.",
            "Pocket emptied! You cleanly gained **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "Caught red-handed! You had to sprint away with **0** coins.",
            "The victim noticed your hand and yelled for help! You fled with **0** coins.",
            "You pulled out lint and an old receipt! **0** coins earned.",
        ],
    },
    "tax_evasion": {
        "title": "TAX EVASION",
        "label": "tax evasion",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.65,
        "min_payout": 6000,
        "max_payout": 18000,
        "success_scenarios": [
            "Wrote off your Discord Nitro as a medical expense and saved {coins} coins.",
            "Funneled dirty funds through a shell company in the Cayman Islands for {coins} coins.",
            "Claimed 14 imaginary cats as dependents on your tax return and pocketed {coins} coins.",
            "Cooked the books so thoroughly the IRS ended up refunding you {coins} coins.",
            "Stored your life savings in an untraceable offshore crypto wallet holding {coins} coins.",
        ],
        "fail_scenarios": [
            "The IRS audited your Discord server and uncovered your fraudulent deductions.",
            "Your personal accountant turned out to be an undercover federal investigator.",
            "Forgot to delete your spreadsheet labeled 'totally_illegal_tax_fraud.xlsx'.",
            "Misspelled your fake identity on the tax forms and triggered an immediate federal audit.",
        ],
        "ephemeral_success": [
            "IRS who? You successfully laundered **{coins}** clean coins into your wallet.",
            "Offshore accounts paid off! You pocketed **{coins}** tax-free coins.",
            "Audit avoided! You swindled the government out of **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "The IRS raided your crib! All your offshore assets were seized and you got **0** coins.",
            "Your accountant snitched to the feds! You walked away empty-handed with **0** coins.",
            "The tax audit caught you! You barely escaped jail time with **0** coins.",
        ],
    },
    "counterfeit": {
        "title": "COUNTERFEIT",
        "label": "counterfeit",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.60,
        "min_payout": 12000,
        "max_payout": 28000,
        "success_scenarios": [
            "Printed a fresh batch of fake banknotes in your basement and laundered {coins} coins at local flea markets.",
            "Forged a fake Monet painting with watercolors and sold it to an eccentric billionaire for {coins} coins.",
            "Manufactured knock-off luxury watches and sold out your inventory online for {coins} coins.",
            "Duplicated high-roller casino chips and cashed them out smoothly for {coins} coins.",
            "Forged rare vintage wine bottles using fermented grape juice and pocketed {coins} coins.",
        ],
        "fail_scenarios": [
            "Your home printer jammed mid-print and started spewing purple bills with Abraham Lincoln winking.",
            "The cashier held your fake bill up to the light and realized George Washington was wearing sunglasses.",
            "Secret Service agents raided your underground workshop after your counterfeit ink supplier turned snitch.",
            "Used scented printer paper by mistake; the bank teller smelled strawberries and called the police.",
        ],
        "ephemeral_success": [
            "Master forger! You successfully circulated fake notes for **{coins}** coins.",
            "The fakes passed inspection! You banked **{coins}** clean coins.",
            "Perfect replica! You laundered **{coins}** coins without suspicion.",
        ],
        "ephemeral_fail": [
            "Your fake bills smudged in the rain! You ran away with **0** coins.",
            "The teller laughed at your fake money and called security! You fled with **0** coins.",
            "Feds busted the printing press! You escaped with **0** coins.",
        ],
    },
    "stab_grandma": {
        "title": "STAB GRANDMA",
        "label": "stab grandma",
        "style": discord.ButtonStyle.primary,
        "win_chance": 0.50,
        "min_payout": 20000,
        "max_payout": 48000,
        "success_scenarios": [
            "Grandma had {coins} coins, you had a knife. It's easy math.",
            "Ambushed grandma at the bingo hall and snatched her purse packed with {coins} coins.",
            "Cornered grandma after her Sunday stroll and walked away with {coins} coins.",
            "Swiped grandma's antique purse loaded with {coins} coins and butterscotch hard candies.",
            "Grandma didn't see the shiv coming. You looted {coins} coins from her walker.",
        ],
        "fail_scenarios": [
            "Grandma pulled out a double-barrel shotgun from her knitting bag and blew your kneecaps off.",
            "Grandma put you in an unbreakable armbar, stole your shoes, and made you apologize.",
            "Turns out grandma is an undefeated underground MMA champion. You woke up in an alley.",
            "Grandma hit you with her titanium walker and threw boiling tea in your face.",
            "Grandma blocked your knife with a cast-iron skillet and hit you with a rolling pin.",
        ],
        "ephemeral_success": [
            "Grandma got folded! You snatched **{coins}** coins from her purse.",
            "You actually stabbed grandma?! Well, at least you got **{coins}** coins out of it.",
            "Easy math! You took down grandma and pocketed **{coins}** coins.",
            "Grandma went down! You made off with **{coins}** coins and some candy.",
        ],
        "ephemeral_fail": [
            "Grandma folded you like laundry! You got beat up and escaped with **0** coins.",
            "Grandma was an underground fighting legend! You woke up in a dumpster with **0** coins.",
            "Grandma broke your arm and took your wallet! You fled with **0** coins.",
        ],
    },
    "arson": {
        "title": "ARSON",
        "label": "arson",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.45,
        "min_payout": 28000,
        "max_payout": 65000,
        "success_scenarios": [
            "Torched a mafia-owned restaurant for insurance money and received a shady briefcase of {coins} coins.",
            "Burned down an abandoned warehouse full of dubious corporate records and collected {coins} coins.",
            "Set fire to a rival gang's clubhouse and snatched their safe containing {coins} coins in the chaos.",
            "Ignited the mayor's yacht during a fireworks show and fished out {coins} coins from the wreckage.",
            "Staged a fiery distraction across town while looting the local jewelry store for {coins} coins.",
        ],
        "fail_scenarios": [
            "Lit the fuse backwards and accidentally set your own pants on fire.",
            "A sudden wind gust blew the fire right back into your face, burning off your eyebrows.",
            "Tripped over your own gasoline can and got stuck inside the flaming barn until firefighters pulled you out.",
            "Accidentally set fire to the fire station; thirty firefighters immediately tackled you.",
        ],
        "ephemeral_success": [
            "Up in smoke! You scorched the place and walked away with **{coins}** coins.",
            "Flames of fortune! You collected **{coins}** coins from the ashes.",
            "Fire bug! The blaze covered your tracks and you secured **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "You burned your own eyebrows off! You fled screaming with **0** coins.",
            "Firefighters tackled you before you could light the match! You got **0** coins.",
            "The sprinklers drenched you and ruined your matches! Empty-handed with **0** coins.",
        ],
    },
    "cyber_heist": {
        "title": "CYBER HEIST",
        "label": "cyber heist",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.38,
        "min_payout": 45000,
        "max_payout": 100000,
        "success_scenarios": [
            "Injected an SQL payload into a crypto exchange's hot wallet and drained {coins} coins untraceably.",
            "Phished a high-profile Discord admin, hijacked the company treasury, and transferred {coins} coins.",
            "Deployed ransomware across a corrupt megacorp's database and extracted a ransom of {coins} coins.",
            "Brute-forced the mainframe of a Swiss offshore bank and wired {coins} coins through multiple mixers.",
            "Hacked the central banking network at 3 AM and diverted a batch transaction of {coins} coins.",
        ],
        "fail_scenarios": [
            "Accidentally opened a reverse shell to the FBI's cyber division and fried your motherboard.",
            "Forgot to turn on your VPN; your real IP address was broadcast on national cybersecurity alerts.",
            "Your mom unplugged the Wi-Fi router right when the decryption script hit 99%.",
            "Downloaded what you thought was a zero-day exploit, but it was just ransomware that locked your own PC.",
        ],
        "ephemeral_success": [
            "Mainframe bypassed! You siphoned **{coins}** coins straight into your cold wallet.",
            "Elite hacker! You cracked the vault and made off with **{coins}** coins.",
            "Zero trace left! You swiped **{coins}** coins from the corporate servers.",
        ],
        "ephemeral_fail": [
            "Cyber police counter-hacked you! You shut down the rig with **0** coins.",
            "Your Wi-Fi cut out during the payload execution! You scored **0** coins.",
            "Firewall locked you out completely! You escaped detection with **0** coins.",
        ],
    },
    "carjacking": {
        "title": "CARJACKING",
        "label": "carjacking",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.70,
        "min_payout": 5000,
        "max_payout": 14000,
        "success_scenarios": [
            "Hotwired a tuned sports car in a downtown parking garage and sold it to a chop shop for {coins} coins.",
            "Pulled a reckless driver out of their luxury sedan at a red light and pawned the vehicle for {coins} coins.",
            "Bypassed an electric supercar's smart lock with a signal repeater and drove off with {coins} coins.",
            "Jacked a delivery van stuffed with high-end designer packages and liquidated the cargo for {coins} coins.",
        ],
        "fail_scenarios": [
            "Attempted to hotwire a manual transmission car, stalled it in front of the owner, and ran away in panic.",
            "Triggered the car's anti-theft immobilizer which locked the doors from inside until police arrived.",
            "The car owner turned out to be an undercover state trooper waiting for someone to try their luck.",
            "Remote tracking kicked in immediately and police deployed spike strips three miles out.",
        ],
        "ephemeral_success": [
            "Grand theft auto! You flipped the stolen ride for **{coins}** coins.",
            "Smooth getaway! The chop shop wired you **{coins}** coins.",
            "Clean boost! You vanished into traffic with **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "The GPS tracker pinged your location! You ditched the car with **0** coins.",
            "The immobilizer trapped you inside! You barely scrambled out with **0** coins.",
            "Owner chased you down with a baseball bat! You fled with **0** coins.",
        ],
    },
    "identity_theft": {
        "title": "IDENTITY THEFT",
        "label": "identity theft",
        "style": discord.ButtonStyle.secondary,
        "win_chance": 0.65,
        "min_payout": 8000,
        "max_payout": 22000,
        "success_scenarios": [
            "Purchased a leaked corporate database on the dark web and drained {coins} coins from abandoned credit lines.",
            "Cloned an oil tycoon's VIP black card and went on a shopping spree, cashing out {coins} coins.",
            "Spoofed a real estate broker's credentials and diverted an escrow deposit of {coins} coins.",
            "Impersonated a tech executive at an overseas bank branch and withdrew {coins} coins.",
        ],
        "fail_scenarios": [
            "Tried using someone's identity who already had a terrible credit score of 350 and got instantly flagged.",
            "Failed the secret security question 'What was your first pet's maiden name?'.",
            "The fraud prevention AI flagged your voice synthesis within three seconds.",
            "Accidentally used your own real email address as the recovery contact.",
        ],
        "ephemeral_success": [
            "Total impersonation! You siphoned **{coins}** coins under a stolen name.",
            "Identity stolen! You claimed **{coins}** coins from their accounts.",
            "Ghost in the machine! You cashed out **{coins}** coins undetected.",
        ],
        "ephemeral_fail": [
            "Fraud alert triggered! The accounts were frozen and you got **0** coins.",
            "Voice verification failed! You hung up and escaped with **0** coins.",
            "Security questions locked you out! You fled with **0** coins.",
        ],
    },
    "smuggling": {
        "title": "SMUGGLING",
        "label": "smuggling",
        "style": discord.ButtonStyle.primary,
        "win_chance": 0.55,
        "min_payout": 16000,
        "max_payout": 38000,
        "success_scenarios": [
            "Concealed rare contraband inside hollowed-out surfboards and cleared customs for {coins} coins.",
            "Navigated a stealth speedboat across maritime borders under dense fog and unloaded cargo for {coins} coins.",
            "Bribed a harbor shipping inspector to overlook a container of exotic merchandise, netting {coins} coins.",
            "Used high-altitude drones to drop restricted luxury goods past border checkpoints for {coins} coins.",
        ],
        "fail_scenarios": [
            "A sniffer dog at customs fell in love with your duffel bag and wouldn't stop barking.",
            "Your GPS malfunctioned in international waters and you drifted right into a Coast Guard cutter.",
            "The harbor crane dropped your shipping container onto the dock, splitting it wide open for everyone to see.",
            "Your fake customs seal was drawn with blue crayon and smelled like grape bubblegum.",
        ],
        "ephemeral_success": [
            "Border cleared! You delivered the contraband for **{coins}** coins.",
            "Smooth smuggler! The buyers paid you **{coins}** coins in unmarked bills.",
            "Cargo delivered! You pocketed **{coins}** coins without customs batting an eye.",
        ],
        "ephemeral_fail": [
            "Coast Guard intercepted your shipment! You dumped the cargo and fled with **0** coins.",
            "K-9 unit alerted border control! You scrambled away with **0** coins.",
            "Customs seized the container! You lost your haul and got **0** coins.",
        ],
    },
    "extortion": {
        "title": "EXTORTION",
        "label": "extortion",
        "style": discord.ButtonStyle.primary,
        "win_chance": 0.48,
        "min_payout": 22000,
        "max_payout": 52000,
        "success_scenarios": [
            "Unearthed compromising surveillance footage of a corrupt senator and collected hush money of {coins} coins.",
            "Discovered insider trading records from a hedge fund manager and squeezed out a payout of {coins} coins.",
            "Acquired audio recordings of a cartel boss's secret truce and traded it for a briefcase of {coins} coins.",
            "Blackmailed a tech CEO threatening to leak their private browser history, receiving {coins} coins.",
        ],
        "fail_scenarios": [
            "Sent the blackmail email from your personal university account with your full student ID attached.",
            "The target hired private mercenaries who tracked down your dead drop location before you arrived.",
            "Your 'incriminating evidence' was just a screenshot of them eating pizza with a fork and knife.",
            "The target went public with the scandal themselves just out of spite and ruined your leverage.",
        ],
        "ephemeral_success": [
            "Hush money secured! You extorted **{coins}** coins from the target.",
            "Leverage paid off! They quietly wired you **{coins}** coins.",
            "Blackmail successful! You collected a briefcase with **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "Target called your bluff! You fled with **0** coins.",
            "Private security staked out the drop! You escaped into the shadows with **0** coins.",
            "Your leverage fell apart! You walked away with **0** coins.",
        ],
    },
    "art_heist": {
        "title": "ART HEIST",
        "label": "art heist",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.40,
        "min_payout": 35000,
        "max_payout": 85000,
        "success_scenarios": [
            "Grappled through the museum skylight, dodged laser grids, and sliced a Renaissance masterpiece for {coins} coins.",
            "Replaced an ancient Roman marble bust with a 3D-printed replica and pawned the original for {coins} coins.",
            "Posed as gallery curators during a private gala and walked out with a Dutch master painting worth {coins} coins.",
            "Cut the power grid to the metropolitan art gallery and snatched a collection of impressionist oils for {coins} coins.",
        ],
        "fail_scenarios": [
            "A sneeze triggered the ultra-sensitive infrared laser motion sensor.",
            "Dropped your glass cutter onto a metal railing, producing an echo that woke up the entire guard barracks.",
            "Got trapped inside the glass display case when the pressure plate reset itself.",
            "Accidentally stole the cafeteria's framed decorative coffee poster instead of the Van Gogh.",
        ],
        "ephemeral_success": [
            "Masterpiece swiped! Black market collectors bought the art for **{coins}** coins.",
            "Lupin the Third style! You lifted the priceless artwork and banked **{coins}** coins.",
            "Clean museum heist! You ghosted the security grid with **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "Laser grid activated! You dove through a window and escaped with **0** coins.",
            "The security glass slammed shut! You barely scrambled free with **0** coins.",
            "Night guard caught you mid-cut! You dropped the canvas and fled with **0** coins.",
        ],
    },
    "bank_vault": {
        "title": "BANK VAULT",
        "label": "bank vault",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.32,
        "min_payout": 55000,
        "max_payout": 135000,
        "success_scenarios": [
            "Tunneled through the sewer system into the bank vault floor and cleaned out safety deposit boxes for {coins} coins.",
            "Cracked the combination of a central bank's underground reserve and loaded gold bullion worth {coins} coins.",
            "Used a thermal lance to burn through 10-inch steel vault doors and extracted stacks of cash totaling {coins} coins.",
            "Subdued the night guards, disabled the seismic sensors, and emptied the main bullion vault for {coins} coins.",
        ],
        "fail_scenarios": [
            "Your thermal drill jammed on the final titanium lock bolt while police cruisers surrounded the perimeter.",
            "Accidentally detonated the C4 charges too early and buried yourself under three tons of reinforced drywall.",
            "A silent seismic alarm went off the instant your drill touched the vault wall.",
            "Forgot the duffel bags in your getaway car and had to flee empty-handed as sirens neared.",
        ],
        "ephemeral_success": [
            "Vault cracked! You made off into the night with **{coins}** coins in heavy loot.",
            "Legendary heist! You drilled the vault clean and hauled away **{coins}** coins.",
            "Payday! The vault gave up its secrets and earned you **{coins}** coins.",
        ],
        "ephemeral_fail": [
            "Silent alarm tripped! SWAT surrounded the bank and you slipped out with **0** coins.",
            "Thermal drill overheated and failed! You aborted the job with **0** coins.",
            "Vault auto-locked! You escaped through the ventilation shafts with **0** coins.",
        ],
    },
    "armored_truck": {
        "title": "ARMORED TRUCK",
        "label": "armored truck",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.25,
        "min_payout": 80000,
        "max_payout": 200000,
        "success_scenarios": [
            "Boxed in an armored transit carrier on the highway, blew open the rear vault doors, and secured {coins} coins.",
            "Used electromagnetic pulses to shut down an armored bank truck and looted sacks of federal reserve cash for {coins} coins.",
            "Coordinated a textbook intercept with spike strips and smoke bombs, hauling away {coins} coins.",
            "Impersonated bank depot security guards and waved the armored truck into an abandoned hangar, taking {coins} coins.",
        ],
        "fail_scenarios": [
            "The armored truck driver rammed through your barricade and left your getaway van spinning in circles.",
            "The rear vault doors were equipped with tear gas canisters that instantly blinded your entire crew.",
            "A police convoy was driving right behind the armored truck when you launched your ambush.",
            "Your explosives only managed to scratch the reinforced bulletproof plating while alarms blared.",
        ],
        "ephemeral_success": [
            "Highway robbery! You cracked the armored truck for **{coins}** coins in cash.",
            "Elite strike! You breached the security convoy and escaped with **{coins}** coins.",
            "Heavy haul! You dragged **{coins}** coins out of the smoking armored transport.",
        ],
        "ephemeral_fail": [
            "The armored convoy fought back! You were forced to retreat empty-handed with **0** coins.",
            "Tear gas blinded you! You scrambled into the getaway car with **0** coins.",
            "Backup arrived in seconds! You abandoned the attack with **0** coins.",
        ],
    },
    "kidnap_ceo": {
        "title": "KIDNAP CEO",
        "label": "kidnap ceo",
        "style": discord.ButtonStyle.danger,
        "win_chance": 0.20,
        "min_payout": 120000,
        "max_payout": 280000,
        "success_scenarios": [
            "Ambushed a corrupt biotech CEO's limousine, held them in a secluded safehouse, and collected a ransom of {coins} coins.",
            "Extracted a mega-corporation chairman during a private helicopter transfer and negotiated {coins} coins in crypto.",
            "Lured an unscrupulous hedge-fund tycoon into an underground parking lot and secured a {coins} coins wire.",
            "Infiltrated a private Mediterranean island villa and held the billionaire owner for a {coins} coins ransom.",
        ],
        "fail_scenarios": [
            "The CEO turned out to be guarded by twelve former Mossad operatives with laser sights.",
            "The ransom bag was stuffed with explosive dye packs and GPS tracking beacons that detonated in your lap.",
            "The board of directors voted NOT to pay the ransom because they wanted the CEO replaced anyway.",
            "Your hostage escaped by slipping out of a bathroom window while you were busy ordering takeout.",
        ],
        "ephemeral_success": [
            "Kingpin move! The corporate board paid the full ransom of **{coins}** coins.",
            "Ultimate extortion! You extracted **{coins}** coins and vanished into thin air.",
            "Hostage released! You secured **{coins}** coins in offshore crypto accounts.",
        ],
        "ephemeral_fail": [
            "FBI hostage rescue team raided the safehouse! You jumped out a window with **0** coins.",
            "The board refused to negotiate! You released the CEO and got **0** coins.",
            "Dye pack exploded and ruined the ransom! You fled covered in pink dye with **0** coins.",
        ],
    },
}


class CrimeLayoutView(discord.ui.LayoutView):
    def __init__(
        self,
        cog: "Earn",
        author: discord.User | discord.Member,
        crime_keys: list[str],
        timeout: float = 60.0,
    ):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.author = author
        self.crime_keys = crime_keys
        self.message: discord.Message | None = None
        self.resolved = False

        self.buttons: list[discord.ui.Button] = []
        self.rows: list[discord.ui.ActionRow] = []

        row_buttons = []
        for k in crime_keys:
            cdata = CRIME_DATA[k]
            btn = discord.ui.Button(
                label=cdata["label"],
                style=cdata.get("style", discord.ButtonStyle.secondary),
            )
            btn.callback = self._make_crime_callback(k)
            self.buttons.append(btn)
            row_buttons.append(btn)
        self.rows.append(discord.ui.ActionRow(*row_buttons))

        self.rebuild(f"### {emote.bloob} what crime do you want to commit?\n-# Pick an option below to commit one!")

    def _make_crime_callback(self, crime_key: str):
        async def callback(interaction: discord.Interaction):
            await self.process_crime(interaction, crime_key)

        return callback

    def rebuild(self, text: str, disabled: bool = False):
        self.clear_items()
        container = discord.ui.Container(accent_colour=None)
        container.add_item(discord.ui.TextDisplay(text))
        container.add_item(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))

        if disabled:
            for btn in self.buttons:
                btn.disabled = True

        for row in self.rows:
            container.add_item(row)
        self.add_item(container)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author.id:
            await embeds.interaction_respond(
                interaction,
                level="deny",
                description="This isn't your crime to commit!",
            )
            return False
        if self.resolved:
            await embeds.interaction_respond(
                interaction,
                level="warn",
                description="A crime has already been committed!",
            )
            return False
        return True

    async def process_crime(self, interaction: discord.Interaction, crime_key: str):
        if self.resolved:
            return
        self.resolved = True

        try:
            # Check cooldown again
            cooldowns = await self.cog.bot.usersdb.get_gambling_cooldowns(str(interaction.user.id))
            can_work, time_left = self.cog.check_cooldown(cooldowns.get("last_worked"), 20)
            if not can_work:
                unix_timestamp = int(time.time() + time_left)
                self.rebuild(
                    f"### {emote.bloob} what crime do you want to commit?\n-# You're on cooldown!",
                    disabled=True,
                )
                await interaction.response.edit_message(view=self)
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"You can commit a **crime** again <t:{unix_timestamp}:R>",
                )

            # Update crime timestamp
            await self.cog.bot.usersdb.update_gambling_cooldowns(
                str(interaction.user.id),
                last_worked=datetime.utcnow(),
            )
            await self.cog.clear_user_crime_selection(str(interaction.user.id))

            crime_data = CRIME_DATA[crime_key]
            success = random.random() < crime_data["win_chance"]

            if success:
                earnings = random.randint(crime_data["min_payout"], crime_data["max_payout"])
                await self.cog.bot.usersdb.add_gambling_wallet(str(interaction.user.id), earnings)

                scenario = random.choice(crime_data["success_scenarios"]).format(
                    coins=self.cog.format_currency(earnings)
                )
                result_text = f"### {interaction.user.name} committed {crime_data['title']}\n{scenario}"

                ephemeral_msg = random.choice(crime_data["ephemeral_success"]).format(
                    coins=self.cog.format_currency(earnings),
                    name=crime_data["label"],
                )

                self.rebuild(result_text, disabled=True)
                await interaction.response.edit_message(view=self)
                await embeds.interaction_respond(interaction, level="success", description=ephemeral_msg)
            else:
                fail_scenario = random.choice(crime_data["fail_scenarios"])
                result_text = f"### {interaction.user.name} failed at {crime_data['title']}\n{fail_scenario}"

                ephemeral_msg = random.choice(crime_data["ephemeral_fail"]).format(name=crime_data["label"])

                self.rebuild(result_text, disabled=True)
                await interaction.response.edit_message(view=self)
                await embeds.interaction_respond(interaction, level="deny", description=ephemeral_msg)

        except Exception as e:
            print(f"[Earn] CrimeLayoutView error: {e}")
            await embeds.interaction_respond(
                interaction,
                level="deny",
                description="Failed to commit crime, please try again later",
            )

    async def on_timeout(self):
        if not self.resolved:
            self.resolved = True
            try:
                self.rebuild(
                    f"### {emote.bloob} what crime do you want to commit?\n-# Crime timed out. You chickened out!",
                    disabled=True,
                )
                if self.message:
                    await self.message.edit(view=self)
            except Exception:
                log.exception("on_timeout failed")


# Raid balance. Loot is a small slice of the vault and the crew can get caught
# by the alarm; every extra raider adds loot and makes the alarm less likely.
RAID_LOOT_MIN = 0.05  # solo raid takes 5-7% of the vault
RAID_LOOT_SOLO_MAX = 0.07
RAID_LOOT_PER_RAIDER = 0.01  # +1% per extra raider
RAID_LOOT_CAP = 0.10  # never more than 10%
RAID_SUCCESS_SOLO = 0.35  # solo raid gets away 35% of the time
RAID_SUCCESS_PER_RAIDER = 0.10
RAID_SUCCESS_CAP = 0.80


class RaidSession:
    """Manages the state and transitions of an interactive bank raid."""

    def __init__(
        self,
        cog: "Earn",
        guild: discord.Guild,
        channel: discord.TextChannel,
        host: discord.Member,
        target: discord.Member,
        target_stash: int,
        stash_source: str,
    ):
        self.cog = cog
        self.bot = cog.bot
        self.guild = guild
        self.channel = channel
        self.host = host
        self.target = target
        self.target_stash = target_stash
        self.stash_source = stash_source
        self.raiders: list[discord.Member] = [host]
        self.status: str = "lobby"  # "lobby", "active", "escaped", "busted", "cancelled"

        self.lobby_end_time = int(time.time() + 30)
        self.active_start_time: float = 0.0
        self.active_end_time: int = 0

        self.max_loot: int = 0
        self.stolen_amount: int = 0
        # Seconds into the active phase when the alarm trips (None = clean run).
        self.alarm_at: float | None = None

        self.message: discord.Message | None = None
        self.victim_dm: discord.Message | None = None
        self.lobby_view: RaidLobbyView | None = None
        self.active_view: ActiveRaidView | None = None
        self.victim_view: VictimDefenseView | None = None
        self.progress_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def _stop_progress(self) -> None:
        # The progress loop itself resolves the raid when time runs out or the
        # alarm trips; cancelling it from inside would abort the payout.
        task = self.progress_task
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def success_chance(self) -> float:
        """Chance the crew gets away without tripping the alarm."""
        extra = max(0, len(self.raiders) - 1)
        return min(RAID_SUCCESS_CAP, RAID_SUCCESS_SOLO + RAID_SUCCESS_PER_RAIDER * extra)

    def lobby_odds_line(self) -> str:
        return (
            f"• **Success Chance**: **{self.success_chance() * 100:.0f}%**\n"
            f"-# More raiders = better odds and a bigger take (up to 10% of the vault)"
        )

    def get_raider_cuts(self) -> dict[int, float]:
        """Return percentage cut for each raider."""
        n = len(self.raiders)
        if n <= 1:
            return {self.host.id: 1.0}
        if n == 2:
            return {self.raiders[0].id: 0.50, self.raiders[1].id: 0.50}
        host_cut = 0.40
        member_cut = 0.60 / (n - 1)
        cuts = {self.host.id: host_cut}
        for r in self.raiders[1:]:
            cuts[r.id] = member_cut
        return cuts

    def format_crew_list(self, current_loot: int | None = None) -> str:
        cuts = self.get_raider_cuts()
        lines = []
        for r in self.raiders:
            pct = cuts.get(r.id, 0.0) * 100
            if current_loot is not None:
                payout = int(current_loot * cuts.get(r.id, 0.0))
                lines.append(f"• {r.mention} ({pct:.0f}%): **+{self.cog.format_currency(payout)}** coins")
            else:
                lines.append(f"• {r.mention} ({pct:.0f}%)")
        return "\n".join(lines)

    async def start_active_phase(self):
        async with self._lock:
            if self.status != "lobby":
                return
            self.status = "active"

        self.active_start_time = time.time()
        self.active_end_time = int(self.active_start_time + 60)

        # 5-10% of the vault, more with a bigger crew
        extra = max(0, len(self.raiders) - 1)
        pct = random.uniform(RAID_LOOT_MIN, RAID_LOOT_SOLO_MAX) + RAID_LOOT_PER_RAIDER * extra
        pct = min(RAID_LOOT_CAP, pct)
        self.max_loot = max(50, int(self.target_stash * pct))
        self.stolen_amount = 0

        # Roll whether the alarm trips, and when. Cashing out before it goes
        # off still gets the crew away with what they have so far.
        if random.random() >= self.success_chance():
            self.alarm_at = random.uniform(4.0, 55.0)

        # Set raid cooldown for all raiders
        for r in self.raiders:
            await self.cog.set_raid_cooldown(r.id, 900)

        # Alert the victim via DM
        await self._send_victim_alert()

        # Build active view and edit message
        self.active_view = ActiveRaidView(self)
        view = self._build_active_view(0, 0.0)

        try:
            if self.message:
                await self.message.edit(view=view, allowed_mentions=NO_PING)
            else:
                self.message = await self.channel.send(view=view, allowed_mentions=NO_PING)
        except Exception as e:
            print(f"[Raid] Failed to update message for active phase: {e}")

        # Start 60-second progress loop task
        self.progress_task = asyncio.create_task(self._active_progress_loop())

    async def _send_victim_alert(self):
        host_display = self.host.name
        if self.bot.inventorydb:
            try:
                if await self.bot.inventorydb.has_active_buff(self.host.id, "fake_id"):
                    host_display = "A Masked Stranger"
            except Exception:
                log.exception("_send_victim_alert failed")

        self.victim_view = VictimDefenseView(self).show(
            "Bank Raid Alert",
            f"**{host_display}** is raiding your vault in **{self.guild.name}**.\nExpires <t:{self.active_end_time}:R>.",
        )
        try:
            self.victim_dm = await self.target.send(view=self.victim_view)
        except (discord.Forbidden, discord.HTTPException):
            pass

    def _build_active_view(self, current_loot: int, progress: float) -> discord.ui.LayoutView:
        return self.active_view.show(
            "Bank Raid",
            f"Raiding **{self.target.name}**'s vault.",
            f"• **Stolen**: **{self.cog.format_currency(current_loot)}** / {self.cog.format_currency(self.max_loot)} coins\n"
            f"• **Expires**: <t:{self.active_end_time}:R>",
            f"**Squad**:\n{self.format_crew_list(current_loot)}",
            who=self.host,
        )

    async def _active_progress_loop(self):
        try:
            while self.status == "active":
                step = 5.0
                if self.alarm_at is not None:
                    until_alarm = self.alarm_at - (time.time() - self.active_start_time)
                    step = max(0.5, min(step, until_alarm))
                await asyncio.sleep(step)
                if self.status != "active":
                    break

                elapsed = time.time() - self.active_start_time
                if self.alarm_at is not None and elapsed >= self.alarm_at:
                    await self.resolve_busted(None, alarm=True)
                    break
                if elapsed >= 60:
                    await self.resolve_escape(None, full_loot=True)
                    break

                progress = min(1.0, elapsed / 60.0)
                self.stolen_amount = int(self.max_loot * progress)
                view = self._build_active_view(self.stolen_amount, progress)

                try:
                    if self.message and self.status == "active":
                        await self.message.edit(view=view, allowed_mentions=NO_PING)
                except Exception:
                    log.exception("_active_progress_loop failed")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Raid] progress loop error: {e}")

    async def resolve_escape(self, interaction: discord.Interaction | None = None, full_loot: bool = False):
        async with self._lock:
            if self.status != "active":
                if interaction and not interaction.response.is_done():
                    await embeds.interaction_respond(
                        interaction, level="warn", description="The raid is no longer active!"
                    )
                return
            self.status = "escaped"

        try:
            self._stop_progress()

            if self.active_view:
                self.active_view.stop()
            if self.victim_view:
                self.victim_view.stop()

            if full_loot:
                final_stolen = self.max_loot
            else:
                elapsed = time.time() - self.active_start_time
                progress = min(1.0, elapsed / 60.0)
                final_stolen = max(10, int(self.max_loot * progress))

            actual_stolen = 0
            if self.stash_source == "bank" and hasattr(self.bot.economydb, "deduct_bank_loot"):
                actual_stolen = await self.bot.economydb.deduct_bank_loot(self.target.id, final_stolen)
                if actual_stolen < final_stolen:
                    rem = final_stolen - actual_stolen
                    actual_stolen += await self.bot.economydb.deduct_wallet_loot(self.target.id, rem)
            else:
                actual_stolen = await self.bot.economydb.deduct_wallet_loot(self.target.id, final_stolen)

            if actual_stolen < 0:
                actual_stolen = 0

            cuts = self.get_raider_cuts()
            payout_lines = []
            if actual_stolen > 0:
                for r in self.raiders:
                    payout = max(1, int(actual_stolen * cuts.get(r.id, 0.0)))
                    await self.bot.economydb.add_wallet(r.id, payout)
                    payout_lines.append(f"• {r.mention}: **+{self.cog.format_currency(payout)}** coins")

            if self.victim_dm:
                try:
                    dm_update = card_view(
                        "Bank Raid",
                        f"Raiders took **{self.cog.format_currency(actual_stolen)}** coins "
                        f"from your vault in **{self.guild.name}**.",
                    )
                    await self.victim_dm.edit(view=dm_update)
                except Exception:
                    log.exception("resolve_escape failed")

            payout_blocks = ["\n".join(payout_lines)] if len(self.raiders) > 1 and payout_lines else []

            result = card_view(
                "Bank Raid",
                f"Successfully raided **{self.target.name}**'s vault for **{self.cog.format_currency(actual_stolen)}** coins.",
                *payout_blocks,
                who=self.host,
            )

            try:
                if interaction and not interaction.response.is_done():
                    await interaction.response.edit_message(view=result, allowed_mentions=NO_PING)
                elif self.message:
                    await self.message.edit(view=result, allowed_mentions=NO_PING)
                else:
                    await self.channel.send(view=result, allowed_mentions=NO_PING)
            except Exception:
                log.exception("resolve_escape failed")
        except Exception as e:
            print(f"[Raid] resolve_escape error: {e}")
        finally:
            self._stop_progress()
            if self.active_view:
                self.active_view.stop()
            if self.victim_view:
                self.victim_view.stop()
            self.cog._active_raids.pop(self.target.id, None)

    async def resolve_busted(self, interaction: discord.Interaction | None, alarm: bool = False):
        async with self._lock:
            if self.status != "active":
                if interaction and not interaction.response.is_done():
                    await embeds.interaction_respond(
                        interaction, level="warn", description="The raiders have already escaped!"
                    )
                return
            self.status = "busted"

        try:
            self._stop_progress()

            if self.active_view:
                self.active_view.stop()
            if self.victim_view:
                self.victim_view.stop()

            total_fines = 0
            fine_lines = []
            work_cog = self.bot.get_cog("Work")

            for r in self.raiders:
                try:
                    r_econ = await self.bot.economydb.get_economy(r.id)
                    r_wallet = int(r_econ.get("wallet", 0))
                except Exception:
                    r_wallet = 2500

                fine_req = max(500, min(30000, int(r_wallet * random.uniform(0.15, 0.25))))
                actual_fine = await self.bot.economydb.deduct_wallet_loot(r.id, fine_req)
                if actual_fine > 0:
                    await self.bot.economydb.add_wallet(self.target.id, actual_fine)
                    total_fines += actual_fine

                fired_note = ""
                if work_cog and hasattr(work_cog, "get_user_job"):
                    try:
                        profile = await work_cog.get_user_job(r.id)
                        job_id = profile.get("job_id")
                        if job_id and job_id != "robber":
                            await work_cog.fire_user(r.id)
                            job_name = (
                                work_cog.JOBS[job_id]["name"]
                                if hasattr(work_cog, "JOBS") and job_id in work_cog.JOBS
                                else job_id
                            )
                            fired_note = f" *(fired from {job_name})*"
                    except Exception:
                        log.exception("resolve_busted failed")

                if actual_fine > 0:
                    fine_lines.append(
                        f"• {r.mention}: paid **{self.cog.format_currency(actual_fine)}** coins{fired_note}"
                    )
                else:
                    fine_lines.append(f"• {r.mention}: had empty pockets (paid 0 coins){fired_note}")

            if self.victim_dm:
                try:
                    fines_text = f"**{self.cog.format_currency(total_fines)}** coins in restitution."
                    if alarm:
                        dm_text = (
                            f"The alarm went off and police caught the raiders in **{self.guild.name}**. "
                            f"You collected {fines_text}"
                        )
                    else:
                        dm_text = f"You defended your vault in **{self.guild.name}** and collected {fines_text}"
                    dm_update = card_view("Bank Raid Defended", dm_text)
                    await self.victim_dm.edit(view=dm_update)
                except Exception:
                    log.exception("resolve_busted failed")

            fine_blocks = ["\n".join(fine_lines)] if len(self.raiders) > 1 and fine_lines else []

            if alarm:
                result = card_view(
                    "Bank Raid Failed",
                    f"The alarm went off in **{self.target.name}**'s vault and the crew got caught.\n"
                    f"**{self.target.name}** collected **{self.cog.format_currency(total_fines)}** "
                    f"coins in restitution.",
                    *fine_blocks,
                    who=self.host,
                )
            else:
                result = card_view(
                    "Bank Raid Defended",
                    f"**{self.target.name}** defended the vault against **{self.host.name}**.\n"
                    f"Collected **{self.cog.format_currency(total_fines)}** coins in restitution.",
                    *fine_blocks,
                    who=self.target,
                )

            try:
                if interaction and not interaction.response.is_done():
                    await interaction.response.edit_message(view=result, allowed_mentions=NO_PING)
                elif self.message:
                    await self.message.edit(view=result, allowed_mentions=NO_PING)
                else:
                    await self.channel.send(view=result, allowed_mentions=NO_PING)
            except Exception:
                log.exception("resolve_busted failed")
        except Exception as e:
            print(f"[Raid] resolve_busted error: {e}")
        finally:
            self._stop_progress()
            if self.active_view:
                self.active_view.stop()
            if self.victim_view:
                self.victim_view.stop()
            self.cog._active_raids.pop(self.target.id, None)


class RaidLobbyView(SessionView):
    def __init__(self, session: RaidSession):
        super().__init__(
            session,
            30.0,
            make_button("Join", discord.ButtonStyle.secondary, self.join_button),
            make_button("Start", discord.ButtonStyle.primary, self.launch_button),
            make_button("Cancel", discord.ButtonStyle.secondary, self.cancel_button),
        )

    def refresh(self) -> "RaidLobbyView":
        session = self.session
        return self.show(
            "Bank Raid",
            f"Planning a bank raid on **{session.target.name}**.\n"
            f"Vault Stash: ~**{session.cog.format_currency(session.target_stash)}** coins ({session.stash_source})",
            f"• **Starts**: <t:{session.lobby_end_time}:R>\n{session.lobby_odds_line()}",
            f"**Squad**:\n{session.format_crew_list()}",
            who=session.host,
        )

    async def on_timeout(self):
        if self.session.status == "lobby":
            await self.session.start_active_phase()

    async def join_button(self, interaction: discord.Interaction):
        if interaction.user.id == self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="You cannot join a raid against yourself!"
            )
        if interaction.user.bot:
            return await embeds.interaction_respond(interaction, level="deny", description="Bots cannot join raids!")
        if any(r.id == interaction.user.id for r in self.session.raiders):
            return await embeds.interaction_respond(
                interaction, level="warn", description="You have already joined this raid squad!"
            )
        if self.session.status != "lobby":
            return await embeds.interaction_respond(
                interaction, level="warn", description="This raid has already started!"
            )

        level = await get_level(self.session.bot, interaction.user.id)
        if level < RAID_LEVEL:
            return await embeds.interaction_respond(
                interaction, level="warn", description=needs_level_text("join a raid", RAID_LEVEL, level)
            )

        can_raid, time_left = await self.session.cog.check_raid_cooldown(interaction.user.id)
        if not can_raid:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description=f"You can **raid** again <t:{int(time.time() + time_left)}:R>",
            )

        try:
            econ = await self.session.bot.economydb.get_economy(interaction.user.id)
            wallet = int(econ.get("wallet", 0))
        except Exception:
            wallet = 0

        if wallet < 500:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description="You need at least **500** coins in your wallet to risk joining a raid!",
            )

        self.session.raiders.append(interaction.user)

        await interaction.response.edit_message(view=self.refresh(), allowed_mentions=NO_PING)

    async def launch_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.host.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the raid leader can launch the raid early!"
            )
        self.stop()
        await interaction.response.defer()
        await self.session.start_active_phase()

    async def cancel_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.host.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the raid leader can cancel the raid!"
            )
        self.session.status = "cancelled"
        self.stop()
        self.session.cog._active_raids.pop(self.session.target.id, None)
        result = card_view(
            "Bank Raid Cancelled",
            f"{self.session.host.mention} cancelled the bank raid on **{self.session.target.name}**.",
            who=self.session.host,
        )
        await interaction.response.edit_message(view=result, allowed_mentions=NO_PING)


class VictimDefenseView(SessionView):
    def __init__(self, session: RaidSession):
        super().__init__(session, 65.0, make_button("Defend", discord.ButtonStyle.danger, self.catch_button))

    async def catch_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the victim of this raid can catch the raiders!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="Too late! The raiders have already escaped!"
            )

        await self.session.resolve_busted(interaction)


class ActiveRaidView(SessionView):
    def __init__(self, session: RaidSession):
        super().__init__(
            session,
            65.0,
            make_button("Cash Out", discord.ButtonStyle.secondary, self.run_away_button),
            make_button("Defend", discord.ButtonStyle.danger, self.catch_button),
        )

    async def run_away_button(self, interaction: discord.Interaction):
        if not any(r.id == interaction.user.id for r in self.session.raiders):
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only members of the raiding crew can cash out early!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="The raid is no longer active!"
            )

        await self.session.resolve_escape(interaction, full_loot=False)

    async def catch_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the target of this raid can catch the raiders!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="Too late! The raiders have already escaped!"
            )

        await self.session.resolve_busted(interaction)


class RobSession:
    """Manages an interactive 30-second multiplayer wallet robbery."""

    def __init__(
        self,
        cog: "Earn",
        guild: discord.Guild,
        channel: discord.TextChannel,
        host: discord.Member,
        target: discord.Member,
        target_wallet: int,
        max_loot: int,
    ):
        self.cog = cog
        self.bot = cog.bot
        self.guild = guild
        self.channel = channel
        self.host = host
        self.target = target
        self.target_wallet = target_wallet
        self.max_loot = max_loot
        self.stolen_amount: int = 0
        self.robbers: list[discord.Member] = [host]
        self.status: str = "active"  # "active", "escaped", "busted", "scrambled"

        self.start_time: float = time.time()
        self.duration: float = 30.0
        self.end_time: int = int(self.start_time + self.duration)

        self.message: discord.Message | None = None
        self.victim_dm: discord.Message | None = None
        self.channel_view: RobChannelView | None = None
        self.victim_view: VictimCatchView | None = None
        self.progress_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    def get_robber_cuts(self) -> dict[int, float]:
        """Return percentage cut for each robber."""
        n = len(self.robbers)
        if n <= 1:
            return {self.host.id: 1.0}
        if n == 2:
            return {self.robbers[0].id: 0.50, self.robbers[1].id: 0.50}
        host_cut = 0.40
        member_cut = 0.60 / (n - 1)
        cuts = {self.host.id: host_cut}
        for r in self.robbers[1:]:
            cuts[r.id] = member_cut
        return cuts

    def _split_loot_exact(self, total_loot: int) -> dict[int, int]:
        """Split loot exactly across robbers so distributed payout equals stolen amount."""
        total_loot = max(0, int(total_loot))
        if total_loot == 0 or not self.robbers:
            return {}

        cuts = self.get_robber_cuts()
        base: dict[int, int] = {}
        fractions: list[tuple[float, int]] = []
        allocated = 0

        for r in self.robbers:
            pct = max(0.0, float(cuts.get(r.id, 0.0)))
            raw = total_loot * pct
            floor_val = int(raw)
            base[r.id] = floor_val
            allocated += floor_val
            fractions.append((raw - floor_val, r.id))

        remainder = total_loot - allocated
        if remainder > 0:
            fractions.sort(key=lambda x: (x[0], -x[1]), reverse=True)
            i = 0
            while remainder > 0 and fractions:
                _, uid = fractions[i % len(fractions)]
                base[uid] = base.get(uid, 0) + 1
                remainder -= 1
                i += 1

        return base

    async def _log_rob_event(
        self,
        user_id: int,
        *,
        profit: int,
        payout_amount: int,
        role: str,
        outcome: str,
        stolen_total: int,
        extra: dict[str, Any] | None = None,
    ) -> None:
        metadata: dict[str, Any] = {
            "role": role,
            "outcome": outcome,
            "target_user": str(self.target.id),
            "target_name": self.target.name,
            "host_user": str(self.host.id),
            "host_name": self.host.name,
            "stolen_total": int(stolen_total),
            "crew_size": len(self.robbers),
            "crew_ids": [int(r.id) for r in self.robbers],
        }
        if extra:
            metadata.update(extra)

        await self.cog._log_economy_event(
            int(user_id),
            "rob",
            bet_amount=0,
            payout_amount=int(max(0, payout_amount)),
            profit=int(profit),
            multiplier=1.0,
            metadata=metadata,
        )

    def format_crew_list(self, current_loot: int | None = None) -> str:
        cuts = self.get_robber_cuts()
        payouts = self._split_loot_exact(current_loot or 0) if current_loot is not None else {}
        lines = []
        for r in self.robbers:
            pct = cuts.get(r.id, 0.0) * 100
            if len(self.robbers) <= 1:
                if current_loot is not None:
                    lines.append(f"• {r.mention}: **+{self.cog.format_currency(current_loot)}** coins")
                else:
                    lines.append(f"• {r.mention}")
            else:
                if current_loot is not None:
                    payout = int(payouts.get(r.id, 0))
                    lines.append(f"• {r.mention} ({pct:.0f}%): **+{self.cog.format_currency(payout)}** coins")
                else:
                    lines.append(f"• {r.mention} ({pct:.0f}%)")
        return "\n".join(lines)

    def _build_active_view(self, current_loot: int, progress: float) -> discord.ui.LayoutView:
        return self.channel_view.show(
            "Robbery",
            f"Robbing **{self.target.name}**.",
            f"• **Stolen**: **{self.cog.format_currency(current_loot)}** coins\n• **Expires**: <t:{self.end_time}:R>",
            f"**Crew**:\n{self.format_crew_list(current_loot)}",
            who=self.host,
            top=f"{self.target.mention}, someone is pickpocketing your wallet.",
        )

    async def _send_victim_alert(self):
        host_display = self.host.name
        if self.bot.inventorydb:
            try:
                if await self.bot.inventorydb.has_active_buff(self.host.id, "fake_id"):
                    host_display = "Masked Stranger"
                elif await self.bot.inventorydb.has_active_buff(self.host.id, "robber_mask"):
                    host_display = "Masked Robber"
            except Exception:
                log.exception("_send_victim_alert failed")

        self.victim_view = VictimCatchView(self).show(
            "Robbery Alert",
            f"**{host_display}** is attempting to rob your wallet in **{self.guild.name}**.\n"
            f"Expires <t:{self.end_time}:R>.",
        )
        try:
            self.victim_dm = await self.target.send(view=self.victim_view)
        except (discord.Forbidden, discord.HTTPException):
            self.victim_dm = None

    async def _progress_loop(self):
        try:
            while self.status == "active":
                await asyncio.sleep(2.5)
                if self.status != "active":
                    break

                elapsed = time.time() - self.start_time
                if elapsed >= self.duration:
                    await self.resolve_full_escape()
                    break

                progress = min(1.0, elapsed / self.duration)
                self.stolen_amount = max(1, int(self.max_loot * progress))
                view = self._build_active_view(self.stolen_amount, progress)

                try:
                    if self.message and self.status == "active":
                        await self.message.edit(view=view, allowed_mentions=NO_PING)
                except discord.HTTPException:
                    pass
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Rob] progress loop error: {e}")

    async def resolve_full_escape(self):
        async with self._lock:
            if self.status != "active":
                return
            self.status = "escaped"

        try:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()

            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()

            host_display = self.host.name
            if self.bot.inventorydb:
                try:
                    if await self.bot.inventorydb.has_active_buff(self.host.id, "fake_id"):
                        host_display = "Masked Stranger"
                    elif await self.bot.inventorydb.has_active_buff(self.host.id, "robber_mask"):
                        host_display = "Masked Robber"
                except Exception:
                    log.exception("resolve_full_escape failed")

            final_stolen = self.max_loot
            actual_stolen = await self.bot.economydb.deduct_wallet_loot(self.target.id, final_stolen)
            if actual_stolen < 0:
                actual_stolen = 0

            if actual_stolen <= 0:
                if self.victim_dm:
                    try:
                        dm_update = card_view(
                            "Robbery Alert",
                            f"**{host_display}** attempted to rob your wallet in **{self.guild.name}**, "
                            f"but you had no coins to take.",
                        )
                        await self.victim_dm.edit(view=dm_update)
                    except Exception:
                        log.exception("resolve_full_escape failed")

                result = card_view(
                    "Robbery",
                    f"Attempted to rob **{self.target.name}**, but their wallet was empty.",
                    who=self.host,
                )
            else:
                payouts = self._split_loot_exact(actual_stolen)
                payout_lines = []

                await self._log_rob_event(
                    self.target.id,
                    profit=-int(actual_stolen),
                    payout_amount=0,
                    role="victim",
                    outcome="full_escape",
                    stolen_total=int(actual_stolen),
                )

                for r in self.robbers:
                    payout = int(payouts.get(r.id, 0))
                    if payout > 0:
                        await self.bot.economydb.add_wallet(r.id, payout)
                    await self._log_rob_event(
                        r.id,
                        profit=int(payout),
                        payout_amount=int(payout),
                        role="robber",
                        outcome="full_escape",
                        stolen_total=int(actual_stolen),
                    )
                    payout_lines.append(f"• {r.mention}: **+{self.cog.format_currency(payout)}** coins")

                if self.victim_dm:
                    try:
                        dm_update = card_view(
                            "Robbery Alert",
                            f"**{host_display}** stole **{self.cog.format_currency(actual_stolen)}** coins "
                            f"from your wallet in **{self.guild.name}**.",
                        )
                        await self.victim_dm.edit(view=dm_update)
                    except Exception:
                        log.exception("resolve_full_escape failed")

                payout_blocks = ["\n".join(payout_lines)] if len(self.robbers) > 1 else []

                result = card_view(
                    "Robbery",
                    f"Successfully stole **{self.cog.format_currency(actual_stolen)}** coins from **{self.target.name}**.",
                    *payout_blocks,
                    who=self.host,
                )

            try:
                if self.message:
                    await self.message.edit(view=result, allowed_mentions=NO_PING)
                else:
                    await self.channel.send(view=result, allowed_mentions=NO_PING)
            except Exception:
                log.exception("resolve_full_escape failed")
        except Exception as e:
            print(f"[Rob] resolve_full_escape error: {e}")
        finally:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()
            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()
            self.cog._active_robs.pop(self.target.id, None)
            try:
                await self.bot.usersdb.update_gambling_cooldowns(
                    str(self.target.id),
                    robbed_cooldown=datetime.utcnow(),
                )
            except Exception:
                log.exception("resolve_full_escape failed")

    async def resolve_early_escape(self, interaction: discord.Interaction):
        async with self._lock:
            if self.status != "active":
                if not interaction.response.is_done():
                    await embeds.interaction_respond(
                        interaction, level="warn", description="The robbery is no longer active!"
                    )
                return
            self.status = "escaped"

        try:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()

            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()

            elapsed = time.time() - self.start_time
            progress = min(1.0, elapsed / self.duration)
            final_stolen = max(10, int(self.max_loot * progress))

            actual_stolen = await self.bot.economydb.deduct_wallet_loot(self.target.id, final_stolen)
            if actual_stolen < 0:
                actual_stolen = 0

            host_display = self.host.name
            if self.bot.inventorydb:
                try:
                    if await self.bot.inventorydb.has_active_buff(self.host.id, "fake_id"):
                        host_display = "Masked Stranger"
                    elif await self.bot.inventorydb.has_active_buff(self.host.id, "robber_mask"):
                        host_display = "Masked Robber"
                except Exception:
                    log.exception("resolve_early_escape failed")

            if actual_stolen <= 0:
                if self.victim_dm:
                    try:
                        dm_update = card_view(
                            "Robbery Alert",
                            f"**{host_display}** attempted to rob your wallet in **{self.guild.name}**, "
                            f"but you had no coins to take.",
                        )
                        await self.victim_dm.edit(view=dm_update)
                    except Exception:
                        log.exception("resolve_early_escape failed")

                result = card_view(
                    "Robbery",
                    f"Attempted to rob **{self.target.name}**, but their wallet was empty.",
                    who=self.host,
                )
            else:
                payouts = self._split_loot_exact(actual_stolen)
                payout_lines = []

                await self._log_rob_event(
                    self.target.id,
                    profit=-int(actual_stolen),
                    payout_amount=0,
                    role="victim",
                    outcome="early_escape",
                    stolen_total=int(actual_stolen),
                )

                for r in self.robbers:
                    payout = int(payouts.get(r.id, 0))
                    if payout > 0:
                        await self.bot.economydb.add_wallet(r.id, payout)
                    await self._log_rob_event(
                        r.id,
                        profit=int(payout),
                        payout_amount=int(payout),
                        role="robber",
                        outcome="early_escape",
                        stolen_total=int(actual_stolen),
                    )
                    payout_lines.append(f"• {r.mention}: **+{self.cog.format_currency(payout)}** coins")

                if self.victim_dm:
                    try:
                        dm_update = card_view(
                            "Robbery Alert",
                            f"**{host_display}** stole **{self.cog.format_currency(actual_stolen)}** coins "
                            f"from your wallet in **{self.guild.name}**.",
                        )
                        await self.victim_dm.edit(view=dm_update)
                    except Exception:
                        log.exception("resolve_early_escape failed")

                payout_blocks = ["\n".join(payout_lines)] if len(self.robbers) > 1 else []

                result = card_view(
                    "Robbery",
                    f"Successfully stole **{self.cog.format_currency(actual_stolen)}** coins from **{self.target.name}**.",
                    *payout_blocks,
                    who=self.host,
                )

            try:
                if not interaction.response.is_done():
                    await interaction.response.edit_message(view=result, allowed_mentions=NO_PING)
                elif self.message:
                    await self.message.edit(view=result, allowed_mentions=NO_PING)
                else:
                    await self.channel.send(view=result, allowed_mentions=NO_PING)
            except Exception:
                log.exception("resolve_early_escape failed")
        except Exception as e:
            print(f"[Rob] resolve_early_escape error: {e}")
        finally:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()
            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()
            self.cog._active_robs.pop(self.target.id, None)
            try:
                await self.bot.usersdb.update_gambling_cooldowns(
                    str(self.target.id),
                    robbed_cooldown=datetime.utcnow(),
                )
            except Exception:
                log.exception("resolve_early_escape failed")

    async def resolve_victim_catch(self, interaction: discord.Interaction):
        async with self._lock:
            if self.status != "active":
                if not interaction.response.is_done():
                    await embeds.interaction_respond(
                        interaction, level="warn", description="The robbers have already escaped!"
                    )
                return
            self.status = "resolving"

        try:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()

            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()

            elapsed = time.time() - self.start_time
            time_ratio = min(1.0, elapsed / self.duration)
            n_robbers = len(self.robbers)

            # Dynamic formula based on time and people:
            # Later in time and more robbers increases chance of scrambling away with scraps
            escape_prob = (time_ratio * 0.65) + ((n_robbers - 1) * 0.12)
            escape_prob = max(0.10, min(0.85, escape_prob))

            is_scramble = random.random() < escape_prob

            if is_scramble:
                self.status = "scrambled"
                accumulated = max(10, int(self.max_loot * time_ratio))
                scramble_fraction = random.uniform(0.20, 0.35)
                scramble_loot = max(1, int(accumulated * scramble_fraction))

                actual_stolen = await self.bot.economydb.deduct_wallet_loot(self.target.id, scramble_loot)
                if actual_stolen < 0:
                    actual_stolen = 0

                if actual_stolen <= 0:
                    dm_card = card_view(
                        "Robbery Defended",
                        f"You intercepted **{self.host.name}** in **{self.guild.name}**. Your wallet had no coins to take.",
                    )
                    channel_card = card_view(
                        "Robbery Defended",
                        f"**{self.target.name}** intercepted **{self.host.name}**. The wallet was empty.",
                        who=self.target,
                    )
                else:
                    payouts = self._split_loot_exact(actual_stolen)
                    payout_lines = []

                    await self._log_rob_event(
                        self.target.id,
                        profit=-int(actual_stolen),
                        payout_amount=0,
                        role="victim",
                        outcome="scramble_escape",
                        stolen_total=int(actual_stolen),
                    )

                    for r in self.robbers:
                        payout = int(payouts.get(r.id, 0))
                        if payout > 0:
                            await self.bot.economydb.add_wallet(r.id, payout)
                        await self._log_rob_event(
                            r.id,
                            profit=int(payout),
                            payout_amount=int(payout),
                            role="robber",
                            outcome="scramble_escape",
                            stolen_total=int(actual_stolen),
                        )
                        payout_lines.append(f"• {r.mention}: **+{self.cog.format_currency(payout)}** coins")

                    dm_card = card_view(
                        "Robbery Alert",
                        f"You intercepted **{self.host.name}** in **{self.guild.name}**. "
                        f"They slipped away with **{self.cog.format_currency(actual_stolen)}** coins.",
                    )

                    payout_blocks = ["\n".join(payout_lines)] if len(self.robbers) > 1 else []

                    channel_card = card_view(
                        "Robbery Intercepted",
                        f"**{self.target.name}** intercepted the robbery.\n"
                        f"Robbers escaped with **{self.cog.format_currency(actual_stolen)}** coins.",
                        *payout_blocks,
                        who=self.target,
                    )
            else:
                self.status = "busted"
                total_fines = 0
                fine_lines = []
                work_cog = self.bot.get_cog("Work")

                for r in self.robbers:
                    try:
                        r_econ = await self.bot.economydb.get_economy(r.id)
                        r_wallet = int(r_econ.get("wallet", 0))
                    except Exception:
                        r_wallet = 1000

                    fine_req = max(250, min(20000, int(r_wallet * random.uniform(0.12, 0.25))))
                    actual_fine = await self.bot.economydb.deduct_wallet_loot(r.id, fine_req)
                    if actual_fine > 0:
                        await self.bot.economydb.add_wallet(self.target.id, actual_fine)
                        total_fines += actual_fine

                        await self._log_rob_event(
                            r.id,
                            profit=-int(actual_fine),
                            payout_amount=0,
                            role="robber",
                            outcome="busted_fine",
                            stolen_total=0,
                            extra={"fine_to_user": str(self.target.id)},
                        )
                        await self._log_rob_event(
                            self.target.id,
                            profit=int(actual_fine),
                            payout_amount=int(actual_fine),
                            role="victim",
                            outcome="busted_restitution",
                            stolen_total=0,
                            extra={"paid_by_user": str(r.id)},
                        )

                    fired_note = ""
                    if work_cog and hasattr(work_cog, "get_user_job"):
                        try:
                            profile = await work_cog.get_user_job(r.id)
                            job_id = profile.get("job_id")
                            if job_id and job_id != "robber":
                                await work_cog.fire_user(r.id)
                                job_name = (
                                    work_cog.JOBS[job_id]["name"]
                                    if hasattr(work_cog, "JOBS") and job_id in work_cog.JOBS
                                    else job_id
                                )
                                fired_note = f" *(fired from {job_name})*"
                        except Exception:
                            log.exception("resolve_victim_catch failed")

                    if actual_fine > 0:
                        fine_lines.append(
                            f"• {r.mention}: paid **{self.cog.format_currency(actual_fine)}** coins{fired_note}"
                        )
                    else:
                        fine_lines.append(f"• {r.mention}: paid 0 coins{fired_note}")

                dm_card = card_view(
                    "Robbery Defended",
                    f"You defended your wallet against **{self.host.name}** in **{self.guild.name}** "
                    f"and collected **{self.cog.format_currency(total_fines)}** coins in restitution.",
                )

                fine_blocks = ["\n".join(fine_lines)] if len(self.robbers) > 1 else []

                channel_card = card_view(
                    "Robbery Defended",
                    f"**{self.target.name}** defended against **{self.host.name}**.\n"
                    f"Collected **{self.cog.format_currency(total_fines)}** coins in restitution.",
                    *fine_blocks,
                    who=self.target,
                )

            if self.victim_dm:
                try:
                    await self.victim_dm.edit(view=dm_card)
                except Exception:
                    log.exception("resolve_victim_catch failed")

            try:
                if self.message:
                    await self.message.edit(view=channel_card, allowed_mentions=NO_PING)
                else:
                    await self.channel.send(view=channel_card, allowed_mentions=NO_PING)
            except Exception:
                log.exception("resolve_victim_catch failed")

            if not interaction.response.is_done():
                reply_text = "You defended your wallet!" if not is_scramble else "You intercepted the robbery!"
                await embeds.interaction_respond(interaction, level="success", description=reply_text)
        except Exception as e:
            print(f"[Rob] resolve_victim_catch error: {e}")
        finally:
            if (
                self.progress_task
                and not self.progress_task.done()
                and self.progress_task is not asyncio.current_task()
            ):
                self.progress_task.cancel()
            if self.channel_view:
                self.channel_view.stop()
            if self.victim_view:
                self.victim_view.stop()
            self.cog._active_robs.pop(self.target.id, None)
            try:
                await self.bot.usersdb.update_gambling_cooldowns(
                    str(self.target.id),
                    robbed_cooldown=datetime.utcnow(),
                )
            except Exception:
                log.exception("resolve_victim_catch failed")


class RobChannelView(SessionView):
    def __init__(self, session: RobSession):
        super().__init__(
            session,
            35.0,
            make_button("Join", discord.ButtonStyle.secondary, self.join_button),
            make_button("Cash Out", discord.ButtonStyle.secondary, self.run_away_button),
            make_button("Defend", discord.ButtonStyle.danger, self.catch_button),
        )

    async def on_timeout(self):
        if self.session.status == "active":
            await self.session.resolve_full_escape()

    async def join_button(self, interaction: discord.Interaction):
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="The robbery is no longer active!"
            )
        if interaction.user.id == self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="You cannot join a robbery against yourself!"
            )
        if interaction.user.bot:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Bots cannot join robberies!"
            )
        if any(r.id == interaction.user.id for r in self.session.robbers):
            return await embeds.interaction_respond(
                interaction, level="warn", description="You have already joined this robbery crew!"
            )
        if any(
            interaction.user.id in [r.id for r in s.robbers]
            for s in self.session.cog._active_robs.values()
            if s != self.session
        ):
            return await embeds.interaction_respond(
                interaction, level="warn", description="You are already participating in another active robbery!"
            )

        level = await get_level(self.session.bot, interaction.user.id)
        if level < ROB_LEVEL:
            return await embeds.interaction_respond(
                interaction, level="warn", description=needs_level_text("join a robbery", ROB_LEVEL, level)
            )

        # Check if joining user is on rob cooldown (1 hour)
        try:
            cooldowns = await self.session.bot.usersdb.get_gambling_cooldowns(str(interaction.user.id))
            can_rob, time_left = self.session.cog.check_cooldown(cooldowns.get("rob_cooldown"), 60)
            if not can_rob:
                unix_ts = int(time.time() + time_left)
                return await embeds.interaction_respond(
                    interaction,
                    level="warn",
                    description=f"You are on robbery cooldown and can rob again <t:{unix_ts}:R>!",
                )
        except Exception:
            log.exception("join_button failed")

        try:
            econ = await self.session.bot.economydb.get_economy(interaction.user.id)
            wallet = int(econ.get("wallet", 0))
        except Exception:
            wallet = 0

        if wallet < 500:
            return await embeds.interaction_respond(
                interaction,
                level="warn",
                description="You need at least **500** coins in your wallet to risk joining a robbery!",
            )

        # Update rob cooldown timestamp for joining accomplice
        try:
            await self.session.bot.usersdb.update_gambling_cooldowns(
                str(interaction.user.id),
                rob_cooldown=datetime.now(UTC),
            )
        except Exception:
            log.exception("join_button failed")

        self.session.robbers.append(interaction.user)

        elapsed = time.time() - self.session.start_time
        progress = min(1.0, elapsed / self.session.duration)
        view = self.session._build_active_view(self.session.stolen_amount, progress)
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(view=view, allowed_mentions=NO_PING)
            elif self.session.message:
                await self.session.message.edit(view=view, allowed_mentions=NO_PING)
        except Exception:
            log.exception("join_button failed")

    async def run_away_button(self, interaction: discord.Interaction):
        if not any(r.id == interaction.user.id for r in self.session.robbers):
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only members of the robbery crew can cash out early!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="The robbery is no longer active!"
            )

        await self.session.resolve_early_escape(interaction)

    async def catch_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the victim of this robbery can catch the robbers!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="Too late! The robbers have already escaped!"
            )

        await self.session.resolve_victim_catch(interaction)


class VictimCatchView(SessionView):
    def __init__(self, session: RobSession):
        super().__init__(session, 35.0, make_button("Defend", discord.ButtonStyle.danger, self.catch_button))

    async def catch_button(self, interaction: discord.Interaction):
        if interaction.user.id != self.session.target.id:
            return await embeds.interaction_respond(
                interaction, level="deny", description="Only the victim of this robbery can catch the robbers!"
            )
        if self.session.status != "active":
            return await embeds.interaction_respond(
                interaction, level="warn", description="Too late! The robbers have already escaped!"
            )

        await self.session.resolve_victim_catch(interaction)


class Earn(commands.Cog):
    """Earning commands for the gambling system"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._user_crime_cache: dict[str, dict[str, Any]] = {}
        self._active_raids: dict[int, Any] = {}
        self._active_robs: dict[int, Any] = {}
        self._raid_cooldowns: dict[int, float] = {}

    def format_currency(self, amount: int) -> str:
        """Format currency with commas"""
        return f"{int(amount):,}"

    async def _log_economy_event(
        self,
        user_id: int,
        event_type: str,
        *,
        bet_amount: int = 0,
        payout_amount: int = 0,
        profit: int = 0,
        multiplier: float = 1.0,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Best-effort BloobChain logging that never interrupts command flow."""
        if not self.bot.economydb:
            return
        try:
            await self.bot.economydb.log_event(
                int(user_id),
                event_type,
                bet_amount=int(bet_amount),
                payout_amount=int(payout_amount),
                profit=int(profit),
                multiplier=float(multiplier),
                metadata=metadata or {},
            )
        except Exception:
            log.exception("_log_economy_event failed")

    async def check_raid_cooldown(self, user_id: int) -> tuple[bool, int]:
        """Check if user is on raid cooldown (15 minutes). Returns (can_raid, seconds_left)."""
        now = time.time()
        if self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                exp = await self.bot.redis.get(f"cooldowns:raid:{user_id}")
                if exp:
                    diff = float(exp) - now
                    if diff > 0:
                        return False, int(diff)
            except Exception:
                log.exception("check_raid_cooldown failed")
        if user_id in self._raid_cooldowns:
            diff = self._raid_cooldowns[user_id] - now
            if diff > 0:
                return False, int(diff)
        return True, 0

    async def set_raid_cooldown(self, user_id: int, duration: int = 900) -> None:
        """Set raid cooldown for user (default 15 minutes)."""
        expiry = time.time() + duration
        self._raid_cooldowns[user_id] = expiry
        if self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                await self.bot.redis.set(f"cooldowns:raid:{user_id}", str(expiry), ttl=duration)
            except Exception:
                log.exception("set_raid_cooldown failed")

    async def get_or_roll_crimes(self, user_id: str, last_worked: Any) -> list[str]:
        """Return 3 crime options for the user. Rolls fresh 3 random crimes if previous cooldown elapsed or cache expired."""
        now_ts = time.time()
        cache_key = f"crime_roll:{user_id}"
        cached_data = None

        if user_id in self._user_crime_cache:
            cached_data = self._user_crime_cache[user_id]
        elif self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                r_data = await self.bot.redis.get(cache_key)
                if r_data and isinstance(r_data, dict):
                    cached_data = r_data
            except Exception:
                log.exception("get_or_roll_crimes failed")

        lw_str = str(last_worked) if last_worked else ""
        if cached_data:
            cached_lw = cached_data.get("last_worked", "")
            rolled_at = cached_data.get("rolled_at", 0)
            crimes = cached_data.get("crimes", [])
            # If same cooldown cycle (last_worked matches), rolled within last 20 minutes, exactly 3 valid crimes:
            if (
                cached_lw == lw_str
                and (now_ts - rolled_at < 1200)
                and len(crimes) == 3
                and all(k in CRIME_DATA for k in crimes)
            ):
                return crimes

        # Roll a fresh random 3 from all available crimes in CRIME_DATA
        available_keys = list(CRIME_DATA.keys())
        selected_keys = random.sample(available_keys, min(3, len(available_keys)))

        new_cache = {
            "last_worked": lw_str,
            "rolled_at": now_ts,
            "crimes": selected_keys,
        }
        self._user_crime_cache[user_id] = new_cache

        if self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                await self.bot.redis.set(cache_key, new_cache, ttl=1800)
            except Exception:
                log.exception("get_or_roll_crimes failed")

        return selected_keys

    async def clear_user_crime_selection(self, user_id: str) -> None:
        """Clear cached crime options after a crime is committed so the next cycle gets a fresh random roll."""
        self._user_crime_cache.pop(user_id, None)
        if self.bot.redis and getattr(self.bot.redis, "enabled", False):
            try:
                await self.bot.redis.delete(f"crime_roll:{user_id}")
            except Exception:
                log.exception("clear_user_crime_selection failed")

    def check_cooldown(self, last_time, cooldown_minutes: int) -> tuple:
        """Check if cooldown has passed. Returns (can_use, time_left_seconds)"""
        if not last_time:
            return True, 0

        if isinstance(last_time, datetime):
            last_time_dt = last_time
        elif isinstance(last_time, str):
            try:
                last_time_dt = datetime.fromisoformat(last_time.replace("Z", "+00:00"))
            except ValueError:
                return True, 0
        else:
            return True, 0

        # Use UTC datetime to match database
        now = datetime.utcnow()

        # Ensure last_time is timezone-naive for comparison
        if last_time_dt.tzinfo is not None:
            last_time_dt = last_time_dt.replace(tzinfo=None)

        cooldown = timedelta(minutes=cooldown_minutes)
        time_passed = now - last_time_dt

        if time_passed >= cooldown:
            return True, 0

        time_left = cooldown - time_passed
        return False, int(time_left.total_seconds())

    @hybrid.command(
        name="earn",
        description="View all available earning methods",
        syntax="{prefix}earn",
        example="{prefix}earn",
        bot="none",
    )
    async def earn(self, ctx: commands.Context):
        """Display all earning methods"""
        try:
            fields = [
                (
                    "Crime (`/economy crime`)",
                    "> Street crimes for fast coins\n> Cooldown: **20 minutes**",
                ),
                (
                    "Robbery (`/economy rob`)",
                    f"> Steal from another player's wallet\n> Cooldown: **1 hour**\n> Needs business level **{ROB_LEVEL}**",
                ),
                (
                    "Work (`/work shift`)",
                    "> Shifts and promotions\n> Cooldown: **Job-based (40-58m)**",
                ),
                (
                    "Scavenge (`/economy pick`)",
                    "> Collect loose coins from the street\n> Cooldown: **20 minutes**",
                ),
                (
                    "Daily (`/daily`)",
                    "> Daily reward and streak bonus\n> Cooldown: **24 hours**",
                ),
                (
                    "Gambling",
                    "> `/bet coinflip` · `/bet slot`\n> High risk coin wagering\n> Every bet gives business XP",
                ),
            ]
            view = card_view(
                "Career Board",
                "Available earning methods and activities.",
                *(f"**{name}**\n{value}" for name, value in fields),
                who=ctx.author,
                footer="Transfer coins with ,transfer • Bank with ,deposit / ,withdraw",
            )
            await ctx.send(view=view)

        except Exception as e:
            print(f"[Earn] earn command failed: {e}")
            return await embeds.deny(ctx, "An error occurred while displaying earning methods")

    @hybrid.command(
        name="crime",
        aliases=["blacked"],
        description="Commit crimes to earn coins",
        syntax="{prefix}crime",
        example="{prefix}crime",
        bot="none",
    )
    async def crime(self, ctx: commands.Context):
        """Commit crimes to earn coins via interactive choices"""
        try:
            # Check crime cooldown (20 minutes)
            cooldowns = await self.bot.usersdb.get_gambling_cooldowns(str(ctx.author.id))
            last_worked = cooldowns.get("last_worked")
            can_work, time_left = self.check_cooldown(last_worked, 20)

            if not can_work:
                unix_timestamp = int(time.time() + time_left)
                return await embeds.warn(ctx, f"You can commit a **crime** again <t:{unix_timestamp}:R>")

            crime_keys = await self.get_or_roll_crimes(str(ctx.author.id), last_worked)
            view = CrimeLayoutView(self, ctx.author, crime_keys)
            msg = await ctx.send(view=view)
            view.message = msg

        except Exception as e:
            print(f"[Earn] crime command failed: {e}")
            return await embeds.deny(ctx, "An error occurred while preparing your crime")

    @hybrid.command(
        name="rob",
        description="Try and steal from someone's pocket with an interactive crew heist",
        syntax="{prefix}rob <user>",
        example="{prefix}rob @bob",
        bot="none",
    )
    @app_commands.describe(target="Who to rob")
    async def rob(self, ctx: commands.Context, target: discord.Member = None):
        """Try and steal coins from someone's pocket (wallet) in a 30s standoff."""
        try:
            level = await get_level(self.bot, ctx.author.id)
            if level < ROB_LEVEL:
                return await embeds.warn(ctx, needs_level_text("rob", ROB_LEVEL, level))

            if target is None:
                return await embeds.warn(ctx, "Please specify a user to rob! Example: `/economy rob`")

            if isinstance(target, str):
                found = await self.bot.find.member(ctx.guild, target)
                if not found.found:
                    return await embeds.warn(ctx, found.error or f"Could not find member `{target}`.")
                target = found.result

            if target.id == ctx.author.id:
                return await embeds.deny(ctx, "You cannot rob yourself!")

            if target.bot:
                return await embeds.deny(ctx, "You cannot rob bots! They have no pockets.")

            # Check if target is already in an active robbery
            if target.id in self._active_robs:
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** is already being robbed right now!",
                )

            # Check if author is already participating in an active robbery
            if any(ctx.author.id in [r.id for r in s.robbers] for s in self._active_robs.values()):
                return await embeds.warn(ctx, "You are already participating in an active robbery!")

            # Check cooldown (1 hour)
            cooldowns = await self.bot.usersdb.get_gambling_cooldowns(str(ctx.author.id))
            can_rob, time_left = self.check_cooldown(cooldowns.get("rob_cooldown"), 60)
            if not can_rob:
                unix_timestamp = int(time.time() + time_left)
                return await embeds.warn(ctx, f"You can **rob** again <t:{unix_timestamp}:R>")

            # Check victim protection cooldown (3 hours)
            target_cooldowns = await self.bot.usersdb.get_gambling_cooldowns(str(target.id))
            can_be_robbed, victim_time_left = self.check_cooldown(target_cooldowns.get("robbed_cooldown"), 180)
            if not can_be_robbed:
                unix_timestamp = int(datetime.utcnow().timestamp() + victim_time_left)
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** was recently robbed and is under protection! They can be robbed again <t:{unix_timestamp}:R>",
                )

            # Check author wallet: need at least 500 coins to pay fines if caught
            author_econ = (
                await self.bot.economydb.get_economy(ctx.author.id)
                if self.bot.economydb
                else await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            )
            author_wallet = int(author_econ.get("wallet", 0))
            if author_wallet < 500:
                return await embeds.warn(
                    ctx,
                    "You need at least **500** coins in your wallet to risk robbing someone!",
                )

            # Check target wallet (do not expose exact balance)
            target_econ = (
                await self.bot.economydb.get_economy(target.id)
                if self.bot.economydb
                else await self.bot.usersdb.get_gambling_economy(str(target.id))
            )
            target_wallet = int(target_econ.get("wallet", 0))
            if target_wallet < 500:
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** needs at least **500** coins in their wallet to be worth robbing!",
                )

            # 50/50 initiation gate: half the time the robbery backfires immediately.
            if random.random() < 0.50:
                await self.bot.usersdb.update_gambling_cooldowns(
                    str(ctx.author.id),
                    rob_cooldown=datetime.now(UTC),
                )

                fine_req = max(500, min(35000, int(author_wallet * random.uniform(0.08, 0.16))))
                actual_fine = await self.bot.economydb.deduct_wallet_loot(ctx.author.id, fine_req)
                if actual_fine > 0:
                    await self.bot.economydb.add_wallet(target.id, actual_fine)

                    await self._log_economy_event(
                        ctx.author.id,
                        "rob",
                        bet_amount=0,
                        payout_amount=0,
                        profit=-int(actual_fine),
                        multiplier=1.0,
                        metadata={
                            "role": "robber",
                            "outcome": "backfire",
                            "target_user": str(target.id),
                            "target_name": target.name,
                        },
                    )
                    await self._log_economy_event(
                        target.id,
                        "rob",
                        bet_amount=0,
                        payout_amount=int(actual_fine),
                        profit=int(actual_fine),
                        multiplier=1.0,
                        metadata={
                            "role": "victim",
                            "outcome": "backfire_fine_received",
                            "paid_by_user": str(ctx.author.id),
                            "paid_by_name": ctx.author.name,
                        },
                    )

                return await ctx.send(
                    view=card_view(
                        "Robbery Backfired",
                        f"Your robbery setup on **{target.name}** failed before it even started.\n"
                        f"You paid **{self.format_currency(actual_fine)}** coins in fines to the victim.",
                        who=ctx.author,
                    )
                )

            # Check target defenses
            if self.bot.inventorydb:
                # 1. Padlock defense (blocks robbery, breaks after use)
                if await self.bot.inventorydb.has_active_buff(target.id, "padlock"):
                    await self.bot.inventorydb.remove_buff(target.id, "padlock")
                    await self.bot.usersdb.update_gambling_cooldowns(
                        str(ctx.author.id),
                        rob_cooldown=datetime.now(UTC),
                    )
                    return await ctx.send(
                        view=card_view(
                            "Robbery Failed",
                            f"**{target.name}**'s wallet was protected by a **Padlock**. The padlock broke.",
                            who=ctx.author,
                        )
                    )

                # 3. Landmine defense (50% explosion chance)
                if await self.bot.inventorydb.has_active_buff(target.id, "landmine"):
                    if random.random() < 0.50:
                        await self.bot.inventorydb.remove_buff(target.id, "landmine")
                        await self.bot.usersdb.update_gambling_cooldowns(
                            str(ctx.author.id),
                            rob_cooldown=datetime.now(UTC),
                        )
                        mine_fine_req = max(500, min(25000, int(author_wallet * 0.25)))
                        actual_fine = await self.bot.economydb.deduct_wallet_loot(ctx.author.id, mine_fine_req)
                        if actual_fine > 0:
                            await self.bot.economydb.add_wallet(target.id, actual_fine)

                            await self._log_economy_event(
                                ctx.author.id,
                                "rob",
                                bet_amount=0,
                                payout_amount=0,
                                profit=-int(actual_fine),
                                multiplier=1.0,
                                metadata={
                                    "role": "robber",
                                    "outcome": "landmine_triggered",
                                    "target_user": str(target.id),
                                    "target_name": target.name,
                                },
                            )
                            await self._log_economy_event(
                                target.id,
                                "rob",
                                bet_amount=0,
                                payout_amount=int(actual_fine),
                                profit=int(actual_fine),
                                multiplier=1.0,
                                metadata={
                                    "role": "victim",
                                    "outcome": "landmine_fine_received",
                                    "paid_by_user": str(ctx.author.id),
                                    "paid_by_name": ctx.author.name,
                                },
                            )
                        return await ctx.send(
                            view=card_view(
                                "Robbery Failed",
                                f"Triggered **{target.name}**'s **Landmine**. You paid **{self.format_currency(actual_fine)}** coins in damages.",
                                who=ctx.author,
                            )
                        )

            # Update cooldown timestamp for initiator
            await self.bot.usersdb.update_gambling_cooldowns(
                str(ctx.author.id),
                rob_cooldown=datetime.now(UTC),
            )

            # Update robbed protection cooldown for target (3 hours)
            await self.bot.usersdb.update_gambling_cooldowns(
                str(target.id),
                robbed_cooldown=datetime.utcnow(),
            )

            # Calculate max loot (35% to 70% of target wallet)
            pct = random.uniform(0.35, 0.70)
            max_loot = max(10, int(target_wallet * pct))

            # Initialize RobSession
            session = RobSession(
                cog=self,
                guild=ctx.guild,
                channel=ctx.channel,
                host=ctx.author,
                target=target,
                target_wallet=target_wallet,
                max_loot=max_loot,
            )
            self._active_robs[target.id] = session

            channel_view = RobChannelView(session)
            session.channel_view = channel_view

            session.message = await ctx.send(
                view=session._build_active_view(0, 0.0),
                allowed_mentions=discord.AllowedMentions(users=[target]),
            )

            # Send victim DM alert
            await session._send_victim_alert()

            # Start 2-3s progress loop task
            session.progress_task = asyncio.create_task(session._progress_loop())

        except Exception as e:
            print(f"[Earn] rob command error: {e}")
            if target and hasattr(target, "id"):
                self._active_robs.pop(target.id, None)
            return await embeds.deny(ctx, "An error occurred while attempting the robbery.")

    @hybrid.command(
        name="raid",
        aliases=["bankrob", "heist"],
        description="Launch an interactive multiplayer bank raid on someone's vault",
        syntax="{prefix}raid <user>",
        example="{prefix}raid @bob",
        bot="none",
    )
    @app_commands.describe(target="Whose bank vault to raid")
    async def raid(self, ctx: commands.Context, target: discord.Member = None):
        """Launch an interactive multiplayer bank raid on a user's vault."""
        try:
            level = await get_level(self.bot, ctx.author.id)
            if level < RAID_LEVEL:
                return await embeds.warn(ctx, needs_level_text("raid", RAID_LEVEL, level))

            if target is None:
                return await embeds.warn(ctx, "Please specify a user to raid! Example: `/economy raid`")

            if isinstance(target, str):
                found = await self.bot.find.member(ctx.guild, target)
                if not found.found:
                    return await embeds.warn(ctx, found.error or f"Could not find member `{target}`.")
                target = found.result

            if target.id == ctx.author.id:
                return await embeds.deny(ctx, "You cannot raid yourself!")

            if target.bot:
                return await embeds.deny(ctx, "You cannot raid bots!")

            # Check raid cooldown (15 minutes)
            can_raid, time_left = await self.check_raid_cooldown(ctx.author.id)
            if not can_raid:
                unix_timestamp = int(time.time() + time_left)
                return await embeds.warn(ctx, f"You can **raid** again <t:{unix_timestamp}:R>")

            # Check author wallet: need at least 1,000 coins to risk raiding
            author_econ = (
                await self.bot.economydb.get_economy(ctx.author.id)
                if self.bot.economydb
                else await self.bot.usersdb.get_gambling_economy(str(ctx.author.id))
            )
            author_wallet = int(author_econ.get("wallet", 0))
            if author_wallet < 1000:
                return await embeds.warn(
                    ctx,
                    "You need at least **1,000** coins in your wallet to risk leading a bank raid!",
                )

            # Check if target is already in an active raid
            if target.id in self._active_raids:
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** is already being raided right now!",
                )

            # Check target stash (bank or wallet)
            target_econ = (
                await self.bot.economydb.get_economy(target.id)
                if self.bot.economydb
                else await self.bot.usersdb.get_gambling_economy(str(target.id))
            )
            bank = int(target_econ.get("bank", 0))
            wallet = int(target_econ.get("wallet", 0))

            if bank >= 1000:
                target_stash = bank
                stash_source = "bank"
            elif wallet >= 1000:
                target_stash = wallet
                stash_source = "wallet"
            else:
                return await embeds.warn(
                    ctx,
                    f"**{target.name}** doesn't have enough coins (minimum 1,000) in their bank or wallet to raid!",
                )

            # Initialize RaidSession
            session = RaidSession(
                cog=self,
                guild=ctx.guild,
                channel=ctx.channel,
                host=ctx.author,
                target=target,
                target_stash=target_stash,
                stash_source=stash_source,
            )
            self._active_raids[target.id] = session

            lobby_view = RaidLobbyView(session)
            session.lobby_view = lobby_view

            session.message = await ctx.send(view=lobby_view.refresh(), allowed_mentions=NO_PING)

        except Exception as e:
            print(f"[Earn] raid command error: {e}")
            if target:
                self._active_raids.pop(target.id, None)
            return await embeds.deny(ctx, "An error occurred while preparing the bank raid.")

    @hybrid.command(
        name="daily",
        aliases=["claim"],
        description="Claim your daily coins with streak bonuses",
        syntax="{prefix}daily",
        example="{prefix}daily",
        bot="none",
    )
    async def daily(self, ctx: commands.Context):
        """Claim daily coins"""
        try:
            # Get daily data from normalized table
            daily_data = await self.bot.usersdb.get_gambling_daily(str(ctx.author.id))

            # Check if user can claim daily
            if daily_data.get("last_claimed"):
                last_claimed = daily_data["last_claimed"]

                now = datetime.utcnow()

                # Ensure last_claimed is timezone-naive for comparison
                if last_claimed.tzinfo is not None:
                    last_claimed = last_claimed.replace(tzinfo=None)

                time_diff = now - last_claimed
                hours_diff = time_diff.total_seconds() / 3600

                if hours_diff < 24:
                    next_claim = last_claimed + timedelta(hours=24)
                    unix_timestamp = int(next_claim.timestamp())
                    return await embeds.warn(ctx, f"You can claim your **daily coins** <t:{unix_timestamp}:R>")

                # Check if streak should continue (claimed within 48 hours)
                should_continue_streak = hours_diff <= 48
                current_streak = daily_data.get("streak", 0) if should_continue_streak else 0
            else:
                current_streak = 0

            # Calculate reward and new streak
            new_streak = current_streak + 1
            base_reward = 500
            bonus = new_streak * 0.10
            reward = int(base_reward * (1 + bonus))

            # Update user's wallet and daily claim
            await self.bot.usersdb.add_gambling_wallet(str(ctx.author.id), reward)
            await self.bot.usersdb.update_gambling_daily(
                str(ctx.author.id), last_claimed=datetime.utcnow(), streak=new_streak
            )

            # Create success message
            description = f"Claimed **{self.format_currency(reward)}** coins"

            if new_streak > 1:
                description += f" **{new_streak} day streak!**"

                # Show next day's potential reward
                next_reward = int(base_reward * (1 + (new_streak + 1) * 0.10))
                description += f", next daily: **{self.format_currency(next_reward)}** coins"
            else:
                description += ", keep your streak for better rewards!"

            return await embeds.success(ctx, description)

        except Exception as e:
            print(f"[Earn] daily command failed: {e}")
            return await embeds.deny(ctx, "An error occurred while claiming your daily reward")

    @hybrid.command(
        name="pick",
        aliases=["beg", "grab"],
        description="Pick up coins from the streets",
        syntax="{prefix}pick",
        example="{prefix}pick",
        bot="none",
    )
    async def pick(self, ctx: commands.Context):
        """Pick up coins from the streets"""
        try:
            # Get cooldowns from normalized table
            cooldowns = await self.bot.usersdb.get_gambling_cooldowns(str(ctx.author.id))

            # Check pick cooldown (20 minutes)
            can_pick, time_left = self.check_cooldown(cooldowns.get("beg_cooldown"), 20)

            if not can_pick:
                unix_timestamp = int(time.time() + time_left)
                return await embeds.warn(ctx, f"You can **pick** again <t:{unix_timestamp}:R>")

            # Calculate pick amount (100-1000 coins)
            beg_amount = random.randint(100, 1000)

            # Random pick messages
            beg_messages = [
                "You found some **crumpled bills** on the street:",
                "You picked up **loose change** from the sidewalk:",
                "You snatched **cash** from someone's **back pocket**:",
                "You spotted **money** lying in the gutter:",
                "You grabbed **bills** that fell out of someone's wallet:",
                "You found **coins** scattered on the ground:",
                "You pickpocketed someone and got",
                "You discovered **cash** under a park bench:",
                "You lifted **money** from an open purse:",
                "You found **bills** blowing in the wind:",
                "You swiped **cash** from a distracted tourist:",
                "You picked up **money** someone dropped:",
            ]

            random_message = random.choice(beg_messages)

            # Update user's wallet and pick cooldown
            await self.bot.usersdb.add_gambling_wallet(str(ctx.author.id), beg_amount)

            await self.bot.usersdb.update_gambling_cooldowns(str(ctx.author.id), beg_cooldown=datetime.utcnow())

            return await embeds.success(ctx, f"{random_message} **{self.format_currency(beg_amount)}** coins!")

        except Exception as e:
            print(f"[Earn] pick command failed: {e}")
            return await embeds.deny(ctx, "An error occurred while picking")


async def setup(bot: commands.Bot):
    cog = Earn(bot)
    slash.mount(bot, cog, "economy", {"earn": None, "crime": None, "rob": None, "raid": None, "pick": None})
    await bot.add_cog(cog)
