# NFL Matchup Desk for shared research

The public entry point is `public_app.py`. It provides the matchup desk, team logs, rankings, player research, and injury reports. Feed data refreshes automatically when due. This entry point uses its own feed cache and leaves out saved notes, manual sportsbook prices, odds credentials, and manual refresh controls.

## Deploy on Streamlit Community Cloud

1. Put the code-only export in a GitHub repository. A private repository keeps the source private even if the app is shared publicly.
2. Sign in at [Streamlit Community Cloud](https://share.streamlit.io/) with access to that repository. Choose **Create app**, select the repository and its branch, and enter `public_app.py` as the main file. Python 3.12 works for this app.
3. In **App settings → Sharing**, select the public setting for a link anyone can open, or leave it private and invite specific viewers. Test the link from a signed-out browser before sharing it. [Deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) · [Sharing settings](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)

The first visitor after a cold start may have to wait for the public data feeds to populate. Community Cloud hibernates idle apps and treats local storage as replaceable. This deployment uses local storage for feed caches. [Hibernation](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app#app-hibernation) · [Storage behavior](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data)

For a local preview, run `python -m streamlit run public_app.py`.

For routine releases, edit and test the shared source in the Windows workspace, then publish the code-only export to the branch configured in Streamlit Cloud. The deployment setup for [nflbet.streamlit.app](https://nflbet.streamlit.app/) used `codex/public-dashboard` with `public_app.py`. Check the app's GitHub settings if the deployment moves. The mini PC has a separate installation. [Cloud update behavior](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app#update-your-app)
