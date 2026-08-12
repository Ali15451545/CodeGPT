"""
CodeGPT — Discord bot ixtisaslaşmış kod üzrə AI köməkçi.

Bu bot Google Gemini Interactions API-dən istifadə edərək (tamamilə pulsuz)
proqramlaşdırma sualları, kod izahı, debug, refactor və s. mövzularda cavab verir.

İstifadə:
  /code <sual>      -> Sürətli kod sualı (slash command)
  !code <sual>       -> Eyni funksiya, mətn əmri kimi
  @CodeGPT <sual>     -> Botu mention edərək sual vermək
  !clear              -> Cari kanalın söhbət yaddaşını sıfırlamaq

Quraşdırma üçün README.md faylına baxın.
"""

import os
import asyncio
import logging
from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv
from google import genai

# --------------------------------------------------------------------------
# Konfiqurasiya
# --------------------------------------------------------------------------

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "1500"))

SYSTEM_PROMPT = (
    "Sən CodeGPT adlı Discord botusan. Sənin ixtisasın proqramlaşdırma və "
    "kod ilə bağlı hər şeydir: alqoritmlər, debuq, kod icmalı, refactor, "
    "arxitektura, kitabxanalar, freymvorklar, DevOps, verilənlər bazaları "
    "və s. Cavablarını qısa, dəqiq və praktiki ver. Kod nümunələrini "
    "həmişə düzgün formatlanmış markdown kod bloklarında (```dil ... ```) "
    "təqdim et. Əgər sual koda aid deyilsə, nəzakətlə bunun sənin əsas "
    "ixtisasın olmadığını bildir, amma yenə də köməkçi ol. İstifadəçi "
    "hansı dildə yazırsa, sən də həmin dildə cavab ver."
)

if not DISCORD_TOKEN:
    raise SystemExit("XƏTA: .env faylında DISCORD_TOKEN tapılmadı.")
if not GEMINI_API_KEY:
    raise SystemExit("XƏTA: .env faylında GEMINI_API_KEY tapılmadı.")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("codegpt")

# --------------------------------------------------------------------------
# Gemini client (Interactions API)
# --------------------------------------------------------------------------

client = genai.Client(api_key=GEMINI_API_KEY)

# Hər kanal üçün son "interaction id"-ni saxlayırıq — Gemini serverdə
# konteksti özü idarə edir, biz sadəcə zənciri davam etdiririk.
channel_last_interaction: dict[int, str] = {}

# --------------------------------------------------------------------------
# Discord bot qurulması
# --------------------------------------------------------------------------

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)


def ask_gemini(channel_id: int, question: str) -> str:
    """Gemini Interactions API-yə sinxron sorğu göndərir və mətn cavabı qaytarır."""
    previous_id = channel_last_interaction.get(channel_id)

    interaction = client.interactions.create(
        model=MODEL_NAME,
        system_instruction=SYSTEM_PROMPT,
        input=question,
        previous_interaction_id=previous_id,
        generation_config={"max_output_tokens": MAX_OUTPUT_TOKENS},
    )

    channel_last_interaction[channel_id] = interaction.id

    answer = (getattr(interaction, "output_text", None) or "").strip()
    if not answer:
        text_outputs = [o.text for o in interaction.outputs if getattr(o, "type", None) == "text"]
        answer = "\n".join(text_outputs).strip()

    return answer or "Cavab alına bilmədi, yenidən cəhd edin."


async def ask_gemini_async(channel_id: int, question: str) -> str:
    """Blocking API çağırışını ayrı thread-də icra edir ki, bot donmasın."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, ask_gemini, channel_id, question)


def split_message(text: str, limit: int = 1900) -> list[str]:
    """Discordun 2000 simvol limitinə uyğun mesajı hissələrə bölür,
    kod bloklarını (```) pozmamağa çalışır."""
    if len(text) <= limit:
        return [text]

    chunks = []
    current = ""
    for line in text.split("\n"):
        if len(current) + len(line) + 1 > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


# --------------------------------------------------------------------------
# Events
# --------------------------------------------------------------------------

@bot.event
async def on_ready():
    log.info("Giriş edildi: %s (ID: %s)", bot.user, bot.user.id)
    try:
        synced = await bot.tree.sync()
        log.info("%d slash command sinxronlaşdırıldı.", len(synced))
    except Exception as e:
        log.error("Slash command sinxronizasiya xətası: %s", e)
    await bot.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.watching, name="kodunuza | /code"
        )
    )


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if bot.user in message.mentions:
        question = message.content.replace(f"<@{bot.user.id}>", "").strip()
        question = question.replace(f"<@!{bot.user.id}>", "").strip()
        if question:
            await handle_question(message.channel, question)
            return

    await bot.process_commands(message)


# --------------------------------------------------------------------------
# Ortaq cavab məntiqi
# --------------------------------------------------------------------------

async def handle_question(channel: discord.abc.Messageable, question: str):
    async with channel.typing():
        try:
            answer = await ask_gemini_async(channel.id, question)
        except Exception as e:
            log.exception("Gözlənilməz xəta")
            await channel.send(f"⚠️ Xəta baş verdi: `{e}`")
            return

    for chunk in split_message(answer):
        await channel.send(chunk)


# --------------------------------------------------------------------------
# Mətn əmrləri (prefix commands)
# --------------------------------------------------------------------------

@bot.command(name="code")
async def code_prefix(ctx: commands.Context, *, question: str = None):
    """!code <sual> — CodeGPT-dən kod sualı soruş."""
    if not question:
        await ctx.send("Sual yazmalısınız. Məsələn: `!code Python-da list comprehension nədir?`")
        return
    await handle_question(ctx.channel, question)


@bot.command(name="clear")
async def clear_history(ctx: commands.Context):
    """!clear — Bu kanaldakı söhbət yaddaşını sıfırlayır."""
    channel_last_interaction.pop(ctx.channel.id, None)
    await ctx.send("🧹 Bu kanal üçün söhbət yaddaşı sıfırlandı.")


# --------------------------------------------------------------------------
# Slash əmrləri
# --------------------------------------------------------------------------

@bot.tree.command(name="code", description="CodeGPT-dən proqramlaşdırma sualı soruş")
@app_commands.describe(question="Sualınızı yazın (məs: bu kodda niə xəta var?)")
async def code_slash(interaction: discord.Interaction, question: str):
    await interaction.response.defer(thinking=True)
    try:
        answer = await ask_gemini_async(interaction.channel_id, question)
    except Exception as e:
        log.exception("Gözlənilməz xəta")
        await interaction.followup.send(f"⚠️ Xəta baş verdi: `{e}`")
        return

    chunks = split_message(answer)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.channel.send(chunk)


@bot.tree.command(name="clear", description="Bu kanalın CodeGPT söhbət yaddaşını sıfırla")
async def clear_slash(interaction: discord.Interaction):
    channel_last_interaction.pop(interaction.channel_id, None)
    await interaction.response.send_message("🧹 Söhbət yaddaşı sıfırlandı.", ephemeral=True)


@bot.tree.command(name="help", description="CodeGPT haqqında məlumat")
async def help_slash(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🤖 CodeGPT",
        description="Kodla bağlı hər sualınızda köməkçiniz.",
        color=discord.Color.blurple(),
    )
    embed.add_field(name="/code <sual>", value="Kod sualı ver", inline=False)
    embed.add_field(name="!code <sual>", value="Eyni funksiya, mətn əmri", inline=False)
    embed.add_field(name="@CodeGPT <sual>", value="Botu mention edərək sual ver", inline=False)
    embed.add_field(name="!clear / /clear", value="Kanalın yaddaşını sıfırla", inline=False)
    embed.set_footer(text="Made by Ali Mammadli")
    await interaction.response.send_message(embed=embed)


# --------------------------------------------------------------------------
# İşə salma
# --------------------------------------------------------------------------

if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
