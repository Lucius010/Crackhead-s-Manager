import discord
from discord.ext import commands, tasks
import datetime
import os
from dotenv import load_dotenv, find_dotenv 

# Load the environment file (.env) reliably by searching up the directory tree
load_dotenv(find_dotenv()) 

# --- CONFIGURATION CONSTANTS ---
# NOTE: Replace the PROJECT_CATEGORY_ID with the ID of the Category (folder) where new channels should be created.
PROJECT_CATEGORY_ID = 1428743188927086674 # <<< REPLACE THIS ID
# --- FIXED: Fetching the correct environment variable name ("DISCORD_TOKEN") ---
BOT_TOKEN = os.getenv("BOT_TOKEN") 
PROJECT_CHANNEL_ID = 1428077764472471562
TARGET_EMOJI = '✅' # The tick emoji

# 1. Setup Intents
intents = discord.Intents.default()
intents.members = True         
intents.reactions = True       
intents.message_content = True  

bot = commands.Bot(command_prefix='!', intents=intents)

# --- 1A. Reaction Added Handler (Instant Access Grant) ---
@bot.event
async def on_raw_reaction_add(payload):
    # Ignore reactions from the bot itself or if the token didn't load
    if payload.user_id == bot.user.id or not BOT_TOKEN:
        return

    # Check if the reaction is the target emoji in the project channel
    if payload.emoji.name == TARGET_EMOJI and payload.channel_id == PROJECT_CHANNEL_ID:
        
        guild = bot.get_guild(payload.guild_id)
        # The message_id of the initial post is the same as the thread ID
        thread = guild.get_channel(payload.message_id)
        
        if not isinstance(thread, discord.Thread):
            return

        # --- Check for "Recruitment Filled" status ---
        filled_tag_name = "Recruitment Filled"
        is_filled = any(tag.name == filled_tag_name for tag in thread.applied_tags)
        
        if is_filled:
            # Recruitment is closed, remove the reaction immediately
            user = guild.get_member(payload.user_id)
            message = await thread.parent.fetch_message(payload.message_id) 
            await message.remove_reaction(payload.emoji, user)
            print(f"Blocked reaction on filled project: {thread.name}")
            return

        # --- Add User to the Thread (Grant Access) ---
        user = guild.get_member(payload.user_id)
        try:
            # Grants the user view and send access to the thread (required if @everyone SEND_MESSAGES is denied)
            await thread.add_user(user)
            print(f"User {user.display_name} joined project: {thread.name}")
        except discord.Forbidden:
            print(f"Bot lacks permission to add user to thread: {thread.name}. Check bot permissions!")
        except Exception as e:
            print(f"Error adding user to thread: {e}")


# --- 1B. Reaction Removed Handler (Instant Access Revoke) ---
@bot.event
async def on_raw_reaction_remove(payload):
    if payload.emoji.name == TARGET_EMOJI and payload.channel_id == PROJECT_CHANNEL_ID:
        
        guild = bot.get_guild(payload.guild_id)
        thread = guild.get_channel(payload.message_id)

        if not isinstance(thread, discord.Thread):
            return

        # --- Remove User from the Thread (Revoke Access) ---
        user = guild.get_member(payload.user_id)
        try:
            await thread.remove_user(user)
            print(f"User {user.display_name} left project: {thread.name}")
        except discord.Forbidden:
            print(f"Bot lacks permission to remove user from thread: {thread.name}")
        except Exception as e:
            print(f"Error removing user from thread: {e}")


# --- 2A. Scheduled Task Setup (Runs every 1 minute) ---
@tasks.loop(seconds=30) 
async def check_project_status():
    await bot.wait_until_ready() 

    project_channel = bot.get_channel(PROJECT_CHANNEL_ID)
    category = bot.get_channel(PROJECT_CATEGORY_ID)
    
    if not project_channel or not category:
        print("Project channel or category not found! Check IDs.")
        return
        
    for thread in project_channel.threads:
        
        if thread.archived or thread.locked:
            continue
            
        # Check 1: 30-Day Expiration (STILL APPLIES TO ALL)
        if thread.created_at < datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30):
            await thread.edit(archived=True, locked=True, reason="Project expired due to 30-day limit.")
            print(f"Archived and locked expired project: {thread.name}")
            continue

        # Check 2: Recruitment Filled (Checking Ticks vs. Required Count)
        
        try:
            proposal_message = await thread.fetch_message(thread.id)
        except Exception:
            continue 

        # Parse the required number of people from the message content
        required_members = 0
        for line in proposal_message.content.split('\n'):
            if line.strip().startswith('Members Needed:'):
                try:
                    required_members = int(line.split(':')[1].strip())
                    break
                except ValueError:
                    continue
        
        if required_members > 0:
            reaction = discord.utils.get(proposal_message.reactions, emoji=TARGET_EMOJI)
            current_participants = reaction.count if reaction else 0
            
            if current_participants >= required_members:
                filled_tag = discord.utils.get(project_channel.available_tags, name="Recruitment Filled")
                
                if filled_tag and filled_tag not in thread.applied_tags:
                    
                    # -----------------------------------------------------------
                    # STEP 1: Get the list of approved users (those who reacted)
                    # -----------------------------------------------------------
                    # FIXED: Use async list comprehension instead of .flatten()
                    users_who_reacted = [user async for user in reaction.users()] 
                    users_who_reacted = [u for u in users_who_reacted if not u.bot]

                    # -----------------------------------------------------------
                    # STEP 2: Define Permissions for the New Channels
                    # -----------------------------------------------------------
                    
                    perms = {
                        thread.guild.default_role: discord.PermissionOverwrite(
                            view_channel=False, 
                            connect=False
                        )
                    }
                    
                    # Grant View/Send/Connect access to each approved user
                    for user in users_who_reacted:
                        # Ensure the user object is a Member object for overwrites
                        member = thread.guild.get_member(user.id)
                        if member:
                            perms[member] = discord.PermissionOverwrite(
                                view_channel=True, 
                                send_messages=True, 
                                connect=True,
                                speak=True
                            )
                        
                    # -----------------------------------------------------------
                    # STEP 3: Create Private Channels
                    # -----------------------------------------------------------
                    
                    channel_name = thread.name.lower().replace(' ', '-')
                    
                    # Create Text Channel
                    text_channel = await thread.guild.create_text_channel(
                        name=f'💬-{channel_name}', 
                        category=category, 
                        overwrites=perms,
                        reason="Project recruitment filled, creating private workspace."
                    )

                    # Create Voice Channel
                    voice_channel = await thread.guild.create_voice_channel(
                        name=f'🔊-{channel_name}', 
                        category=category, 
                        overwrites=perms,
                        reason="Project recruitment filled, creating private workspace."
                    )
                    
                    # Send a welcome message
                    user_mentions = ", ".join([u.mention for u in users_who_reacted])
                    await text_channel.send(
                        f"**Recruitment Filled! 🎉**\n\n"
                        f"{user_mentions}, your dedicated project workspace is ready! "
                        f"**Text Channel:** {text_channel.mention}\n"
                        f"**Voice Channel:** {voice_channel.mention}\n"
                        f"The original proposal post has been locked."
                    )

                    # -----------------------------------------------------------
                    # STEP 4: Lock the original Forum Post and Update Tag
                    # -----------------------------------------------------------
                    
                    new_tags = thread.applied_tags + [filled_tag]
                    
                    await thread.edit(
                        applied_tags=new_tags, 
                        locked=True, 
                        reason="Recruitment Goal Reached and workspace created."
                    )
                    
                    print(f"Recruitment closed and workspace created for: {thread.name}")


# --- 2B. Start the Task and Bot ---
@bot.event
async def on_ready():
    # Fetch all guilds so the bot has access to member data immediately
    for guild in bot.guilds:
        # FIXED: Use guild.chunk() to fetch all members reliably for Intents.members
        await guild.chunk() 
    
    print(f'{bot.user} is connected and ready.')
    
    if not check_project_status.is_running():
        check_project_status.start()

# Final line to run the bot
bot.run(BOT_TOKEN)
