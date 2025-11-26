# Wrestling Bot

A feature-rich Discord bot for wrestling fans that allows users to collect wrestler cards, engage in complex battles, play mini-games, and climb the leaderboards.

## Features

- **Card Collection**: Collect cards of your favorite wrestlers, each with unique attributes and styles
- **Training System**: Train your wrestlers with various moves to improve their performance
- **Advanced Battle System**: Challenge users in 1v1, 2v2, 3v3, and 4-player Battle Royal matches.
- **Style Advantages**: Utilize wrestler styles (High Flyer, Brawler, Heavyweight, Technician) for tactical advantage
- **Economy System**: Earn coins through battles and daily rewards
- **Atlas Word Game**: A competitive word game where players name wrestlers based on the last letter.
- **Multiple Leaderboards**: Compete for the top spot in Balance, Battle Streak, Team Value, and Atlas Wins.

## Commands

### General Commands
- `/help [command]` - Get help with bot commands.
- `/ping` - Check the bot's connection performance.
- `/privacy` - Displays the bot's Privacy Policy.

### Economy & Profile
- `/profile [user]` - View your or another user's profile.
- `/balance [user]` - Check your or another user's coin balance.
- `/daily` - Claim your daily rewards and maintain your streak.
- `/claim` - Claim a random wrestler card every hour.
- `/cooldowns` - Check your command cooldowns.
- `/news [user]` - View a user's recent activity feed.
- `/results [user]` - Check a user's last 5 battle results.
- `/reset` - Create a new account.

### Card Management
- `/stars` - View your card collection.
- `/select` - Select up to 3 cards for your active battle team.
- `/team [user]` - View a user's selected team.
- `/train` - Train a card to learn new moves.
- `/buy <player>` - Buy a wrestler card from the market.
- `/sell <name>` - Sell one of your wrestler cards.
- `/multisell` - Sell a range of cards by their ID.
- `/pack` - Buy a standard card pack using XP Stars.

### Battle System
- `/battle [opponent]` - Challenge a user to a 1v1 match.
- `/ring` - Compete in a solo PvE match to earn trophies and climb leagues.
- `/battle-2v2 <team_members>` - Start a 2v2 tag team battle.
- `/battle-stats` - View your personal battle statistics.
- `/battle-guide` - Learn about the battle system, styles, and rewards.

### Leaderboards
- `/leaderboard balance` - View the top 10 richest players.
- `/leaderboard streak` - View the top 10 longest battle win streaks.
- `/leaderboard team` - View the top 10 most valuable teams.
- `/leaderboard atlas` - View the top 10 Atlas game champions.
- `/leaderboard trophies` - View the top 10 players by Ring Match trophies.

### Games
- `/atlas start` - Start a game of wrestler Atlas.
- `/atlas leave` - Leave the current Atlas game.
- `/atlas end` - Force end the current game (Host Only).
- `/atlas status` - Check the status of the current game.
- `/atlas history` - See wrestlers used in the current game.
- `/atlas stats [user]` - Check a user's Atlas game statistics.
- `/trivia` - Start a wrestling trivia question for coins.
- `/slots <bet>` - Play the slots machine (bet from 1 to 3,000).
- `/spin` - Spin the wheel for daily rewards.

### Admin Commands
- `/maintenance enable` - Enable maintenance mode.
- `/maintenance disable` - Disable maintenance mode.
- `/maintenance status` - Check maintenance status and active games.
- `/add <user> <balance> [xp_star]` - Add balance or XP stars to a user.
- `/minus <user> <balance> [xp_star]` - Subtract balance or XP stars from a user.

## Installation

### Prerequisites
- Python 3.8 or higher
- MongoDB database
- Discord Bot Token

### Setup
1. Clone the repository
```bash
git clone https://github.com/NITeshGitH/Slam-Guru.git
cd wrestling-bot
```

2. Install dependencies
```bash
pip install -r requirements.txt
```

3. Set up environment variables (create a `.env` file)
```
DISCORD_TOKEN=your_discord_bot_token
MONGODB_URI=your_mongodb_connection_string
```

4. Start the bot
```bash
python main.py
```

## Deployment

### Railway Deployment
1. Push your code to a GitHub repository (private or public)
2. Connect your GitHub account to Railway
3. Create a new project in Railway and select your repository
4. Add the required environment variables
5. Deploy the application

### MongoDB Atlas Setup
1. Create a free MongoDB Atlas account
2. Set up a cluster and database
3. Create a database user with appropriate permissions
4. Configure network access
5. Get your connection string and add it to your Railway environment variables

## Database Structure

The bot uses MongoDB with the following main collections:
- `users` - Stores user profiles, balances, statistics, and team selections.
- `cards` - Contains all wrestler card information and attributes.
- `bans` - Manages user bans from the bot.
- `maintenance` - Handles the bot's maintenance mode status.
- `bot_status` - Tracks overall bot status and statistics.

## UPDATES

### Recent Battle System Enhancements
The Slam Guru has been significantly enhanced with a modular battle system supporting multiple match formats:

#### New Battle Modes
- **1v1 Battles**: Enhanced strategic combat with improved mechanics
- **2v2 Team Battles**: Coordinated team-based wrestling matches  
- **3v3 Team Battles**: Large-scale team coordination and strategy
- **Battle Royal**: 4-player elimination matches

#### Enhanced Features
- **Crowd-Driven Finishers**: Excitement meter builds during battles, enabling special finisher moves
- **Anti-Snowball Momentum**: Catch-up mechanics prevent runaway victories
- **Environment System**: 6 different match environments (Steel Cage, Hell in a Cell, etc.) with unique effects
- **Strategic Team Setup**: Interactive pre-battle team arrangement system
- **Enhanced Commentary**: Context-aware commentary system for immersive experience

#### Technical Improvements
- **Modular Architecture**: Battle logic split into specialized modules (`gameplay_1v1.py`, `gameplay_team.py`, `gameplay_royal.py`)
- **Improved Error Handling**: Robust database retry mechanisms and better error recovery
- **Clean Code Structure**: Centralized utilities in `gameplay_utils.py` with proper separation of concerns

#### Atlas Game & New Leaderboards
- **Atlas Word Game**: A new mini-game, `/atlas start`, challenges players to a battle of wits naming wrestlers.
- **Command Groups**: Commands have been organized into groups for a cleaner experience (e.g., `/leaderboard team`, `/atlas stats`).
- **New Leaderboards**:
  - `/leaderboard team`: Ranks players by the total value of their selected team.
  - `/leaderboard atlas`: Ranks players by their total number of Atlas game wins.
- **Performance Enhancements**: Ranking calculations are now significantly faster and more efficient.

## Contributing

Contributions are welcome! Please feel free to submit a Pull Request.

## License

This project is licensed under the MIT License - see the LICENSE file for details.