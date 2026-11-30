# Fischl - Your All-in-One Hoyoverse Utility Discord Bot

![Fischl Servers](https://img.shields.io/badge/200+-guilds-blue)
![Fischl Members](https://img.shields.io/badge/300,000+-members-green)

Fischl is a multi-purpose, Genshin Impact-themed Discord bot designed to enhance your server with a variety of features. If you're managing a community or just looking to add some flair, Fischl offers tools to keep your server engaging and organized.

## Features

* **Ticket System**: Facilitates private support channels between your staff and members seeking assistance.
* **Co-Op System**: Organizes Genshin co-op requests, preventing clutter in your channels.
* **Welcomer**: Greets new members with custom welcome images, helping them feel at home.
* **Topic Generator**: Provides random Genshin Impact topics to keep your server's chat lively.
* **Chat Minigames**: Spawns random mini-games in active chats to keep your server engaged.
* **Partnership Panels**: Streamline and manage server partnerships efficiently with organized request threads and custom panel embeds.
* **Birthday Wishes**: Celebrates your server members’ birthdays with messages from their favorite Genshin Impact characters.
* **Genshin Font Generator**: Create stylized text resembling the Genshin Impact font for use in your server.
* **Sticky Messages**: Pin important messages that remain visible across channels.

## Installation

Fischl is a cloud-hosted bot, so you **do not need to clone or run it yourself**. To get started:

1. **Invite Fischl to your server** using the official invite link: [Invite Fischl](https://discord.com/api/oauth2/authorize?client_id=732422232273584198&scope=bot%20applications.commands)

2. **Access the dashboard** to configure settings, enable features, and view analytics: [Fischl Dashboard](https://fischl.app/dashboard)

3. **Start using commands** directly in your server. Use `/help` to view all the functionalities and commands.

## Contributing

Contributions are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to send a change, and [AGENTS.md](AGENTS.md) has the rules and a map of the code.

```bash
pip install -r requirements.txt pytest pytest-asyncio pre-commit
pytest
pre-commit run --all-files
```

## Deployment

Every push to `main` is deployed by the `deploy` job in `.github/workflows`. It connects to the server over SSH, pulls `main` and runs `scripts/deploy.sh`, which rebuilds and restarts the containers, checks they stay up and goes back to the last good commit if they do not.

The job needs three repository secrets: `VPS_SSH_KEY` (private key that is only allowed to deploy), `VPS_HOST` (`user@host`) and `VPS_KNOWN_HOSTS` (the server's host key line). To deploy by hand, run `scripts/deploy.sh` on the server.

## Support

If you encounter issues or have questions, join our [support server](https://discord.gg/BXkc8CC4uJ).

## License

All rights reserved. The code is public so people can read it and send pull requests, but please don't run, copy or reuse it without asking me first. You use Fischl by inviting the official Discord bot. The details are in [LICENSE](LICENSE). The Genshin Impact art under `assets/` belongs to HoYoverse, and this project is unofficial and not endorsed by HoYoverse.
