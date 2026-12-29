# Personal Spotify player control (no streaming or lighting integration)

The original JoLight Spotify client provides PKCE authorization, current
playback metadata, device selection and explicit remote-control operations
on the user's own official Spotify player. This public version hardens token
custody and the one-time callback. It is a standalone personal-use client,
not a Spotify-linked lighting controller, event player or browser streaming
application.

Spotify's [Developer Policy](https://developer.spotify.com/personal/documentation/policy)
restricts commercial/public playback and synchronization of Spotify recordings
with visual media. Do not connect this adapter's metadata or events to
automatic JoLight visuals, show planning, audio processing or public/commercial
playback. The original unprotected browser `/token` endpoint and Web Playback
SDK page are intentionally not included; use an official Spotify personal
player. No audio, album art or music files are downloaded or bundled.
If presenting metadata in a future personal UI, follow the applicable Spotify
attribution and link-back rules. The client provides no public or remote
sharing of the user's playback state.

## Explicit personal authorization

Create your own eligible Spotify developer application and register the exact
numeric loopback callback `http://127.0.0.1:43821/callback` (see
[PKCE](https://developer.spotify.com/personal/documentation/web-api/concepts/authorization-code-pkce-flow)
and [redirect URI rules](https://developer.spotify.com/personal/documentation/web-api/concepts/redirect_uri)).
No client secret, app ID, token or account data is supplied in this repository.
The example settings file is intentionally blank. Account/plan eligibility and
the Spotify app's allowed users still apply.

`SpotifyClient(base_dir, event_callback=None, private_root=None)` uses an
in-memory session by default and does not read or write project config,
credentials or old installations. Call `save_client_id()` with the user's
actual app ID, then `begin_login()` only when the user chooses to authorize.
It opens the Spotify consent page and a short-lived, numeric loopback
callback. The one-time state and verifier are bound to the exact selected
client and registered callback; the callback serves no token or player page.
It is not a network login service. No automatic polling occurs after login.

On a POSIX host the user can explicitly select an existing owned private
directory (mode 0700) via `private_root`; files are checked and written
atomically with mode 0600. The optional blank example can be copied into
that private directory as `spotify_settings.json` with mode 0600. Never use a
repository, synchronized public directory or shared folder. On Windows and
other platforms without the verified POSIX directory contract, keep the
in-memory session; this public version does not claim Windows credential-vault
persistence. An older installation's token file is not imported. The
original browser page and its token endpoint remain excluded.

## Personal control interface

The existing method names `playback_state()`, `devices()`, `play()`,
`pause()`, `next_track()`, `previous_track()`, `seek()` and `transfer()`
are explicit personal player actions. No arbitrary API path or audio endpoint
is admitted. Configure read-only scope if player mutation is not wanted.
`is_connected()` is a local token indicator, not a live service probe.
`start_polling()` is explicit, stops on provider errors and publishes personal
state to its supplied callback only. Stop polling with `stop()`; this is not
a token revocation or account logout. Do not store or share the playback
metadata or use it for an automated light show.

An official Spotify player may require Premium and current account/app
authorization. No actual Spotify login or player action was executed by the
tests.

## Tests

```sh
python -m unittest discover -s tests -p test_spotify_personal.py -v
```

All account responses are synthetic. Loopback callback tests replace both
browser launch and the token exchange; no real service request is required.
