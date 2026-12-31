# Getting your keys

Seek works without any of these. You only need them for some lists:

| You want to | Get this | Takes about |
|---|---|---|
| Import your **private** YouTube playlists or Liked videos | [Google client ID and secret](#google-client-id-and-secret) | 5 minutes |
| Import a public YouTube playlist with **more than 15 videos** | [YouTube API key](#youtube-api-key) | 5 minutes |
| Import a Discogs wantlist, or see a Discogs label or artist in Catalogues | [Discogs token](#discogs-token) | 1 minute |

They are all free. With the Google client ID and secret you do not need the YouTube API key, because signing in covers long playlists too.

Everything goes into **Preferences → Plugins → Seek → Settings** in Nicotine+. Treat keys like passwords: do not post them, and leave them out of screenshots.

## Google client ID and secret

Google only shows private playlists to registered programs. Registering Seek for everybody is a long process meant for companies, but Google has a short one for programs that only you use. It is called Personal mode.

If that sounds like too much, set the playlist to **unlisted** on YouTube and paste its link instead.

1. Open Google's [Personal mode page](https://console.cloud.google.com/auth/overview/personal). Sign in with **the Google account that has your playlists**, because no other account will work.
2. If it asks for a project, let it create a new one. Google calls it `personal-mode-app`.
3. Choose **Desktop app** as the application type, accept the terms, and click **Continue**.
4. Google now shows your **Client ID** and **Client secret**. Copy both into Seek's settings right away. **Google shows the secret only this once.** The ID ends in `.apps.googleusercontent.com`.
5. Open the [YouTube Data API v3 page](https://console.cloud.google.com/apis/library/youtube.googleapis.com), check that the project from step 2 is selected at the top, and click **Enable**.
6. In Nicotine+, open the **Seek** tab, click **Import…**, then **Sign In to YouTube**. Your browser opens. If there is a box for YouTube, tick it, and agree.

Seek can only look at your YouTube account, not change it.

**Did you set this up before, with yourself as a test user?** That still works, but Google makes you sign in again every week. A project cannot be switched to Personal mode later, so follow the steps above with a new project to get rid of that.

## YouTube API key

1. Open the [Google Cloud Console](https://console.cloud.google.com/projectcreate) and create a project. Any name will do.
2. Open the [YouTube Data API v3 page](https://console.cloud.google.com/apis/library/youtube.googleapis.com), check that your project is selected at the top, and click **Enable**.
3. Open [Credentials](https://console.cloud.google.com/apis/credentials), click **Create credentials**, and choose **API key**.
4. Google wants to know what the key is for. Under the API restrictions, choose **YouTube Data API v3**. Leave everything else as it is.
5. Click **Create**, and copy the key into **YouTube API key** in Seek's settings.

## Discogs token

1. Sign in to Discogs and open [Settings → Developers](https://www.discogs.com/settings/developers).
2. Click **Generate new token**.
3. Copy the token into **Discogs token** in Seek's settings. You do not need to create an application there.

## When it does not work

| What you see | What to do |
|---|---|
| "Google did not accept the client ID and secret" | Copy both again, without spaces. If you no longer have the secret, open [Clients](https://console.cloud.google.com/auth/clients), click your client, and choose **Add Secret** for a new one |
| `client_user_mismatch` in the browser | You signed in with a different Google account than the one that made the project |
| "Google said no", "not enabled in your Google project" or "403: Forbidden" | Enable the YouTube Data API (step 5) in the **same project** as your client ID. If you have several projects, this is easy to mix up. Then wait a few minutes. If it still fails, click **Sign Out**, sign in again, and tick the box for YouTube if there is one |
| "YouTube did not accept the API key" | The YouTube Data API is not enabled in the project of the key, or the key is restricted to something else |
| Google wants you to sign in again every week | Your project is in testing. See "Did you set this up before" above |

Google changes these pages now and then. If a step looks different for you, please [tell us](https://github.com/IvaKap/seek-nicotine-plugin/issues).
