"""Official-API clients for connected social accounts (OAuth 2.0 only; no scraping, no passwords).

Each provider implements:
  authorize_url(state, verifier, redirect_uri)  -> URL to send the user to
  exchange(code, verifier, redirect_uri)        -> list of account dicts to store
  check(account)                                -> raises ApiError if the token no longer works
  can_detect(account)                           -> whether recent posts can be listed via the API
  recent_posts(account, since, until)           -> [{"id", "url", "created"}]
  resolve_url(account, url)                     -> {"id", "url"} for a pasted post URL
  find_existing_comment(account, post_id, text) -> comment id if our link is already there, else None
                                                   (raises NotSupported when the API can't tell us)
  comment(account, post_id, text)               -> new comment id
  refresh(account)                              -> new token fields (optional)

`account` is a dict with decrypted "access_token" / "refresh_token" plus the stored columns.
"""
import base64
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import config
from .timeutil import UTC, iso, parse_iso, utcnow


class ApiError(Exception):
    """A platform API call failed.

    auth=True        token expired/revoked: the account must be reconnected (permanent).
    ambiguous=True   no response was received, so the action may or may not have happened.
    unsupported=True the platform/tier doesn't allow this call (permanent).
    transient=True   temporary problem (rate limit, 5xx, network): safe to retry later.
    retry_after      seconds the platform asked us to wait, when it said so.
    """

    def __init__(self, message, status=None, auth=False, ambiguous=False, unsupported=False, transient=False,
                 retry_after=None, code=None):
        super().__init__(message)
        self.status, self.auth, self.ambiguous, self.unsupported = status, auth, ambiguous, unsupported
        self.transient, self.retry_after, self.code = transient or ambiguous, retry_after, code


class NotSupported(Exception):
    pass


def _transport(method, url, headers, body, timeout):
    """Real network call. Tests replace this function; nothing else does."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, dict(resp.headers), resp.read()


def http(method, url, *, params=None, form=None, json_body=None, headers=None, timeout=25):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    headers = {"User-Agent": "LinkReminder/1.1", "Accept": "application/json", **(headers or {})}
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_body is not None:
        body = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    try:
        status, resp_headers, raw = _transport(method, url, headers, body, timeout)
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b""
        raise _api_error(exc.code, raw, dict(exc.headers or {})) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        if method == "GET":
            raise ApiError(f"Network problem reaching the platform ({exc}).", transient=True) from None
        raise ApiError(f"No response from the platform ({exc}).", ambiguous=True) from None
    if status >= 400:
        raise _api_error(status, raw, resp_headers)
    data = json.loads(raw) if raw.strip() else {}
    return data, {k.lower(): v for k, v in resp_headers.items()}


# Meta error codes that mean "try again later": unknown/service errors and the various rate limits.
META_TRANSIENT = {1, 2, 4, 17, 32, 341, 613, 80001, 80002, 80005, 80006}


def _retry_after(headers):
    h = {k.lower(): v for k, v in (headers or {}).items()}
    if h.get("retry-after", "").strip().isdigit():
        return int(h["retry-after"])
    reset = h.get("x-rate-limit-reset", "").strip()  # X: epoch seconds when the window resets
    if reset.isdigit():
        return max(0, int(reset) - int(utcnow().timestamp()))
    return None


def _api_error(status, raw, headers=None):
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    err = data.get("error") if isinstance(data.get("error"), dict) else {}
    msg = (err.get("message") or data.get("message") or data.get("error_description") or data.get("detail")
           or data.get("title") or (data.get("error") if isinstance(data.get("error"), str) else "")
           or raw[:200].decode("utf-8", "replace"))
    code = err.get("code")
    auth = status == 401 or code == 190  # 190 = Meta invalid/expired token
    transient = (status in (429, 500, 502, 503, 504) or code in META_TRANSIENT or bool(err.get("is_transient"))) and not auth
    unsupported = (status == 403 or code in (10, 200, 3)) and not auth and not transient  # permission / tier not granted
    return ApiError(f"HTTP {status}: {msg}", status=status, auth=auth, unsupported=unsupported, transient=transient,
                    retry_after=_retry_after(headers), code=code)


def contains_link(text, link):
    return bool(text) and link.rstrip("/") in text


# ====================================================================== Meta (Facebook Pages + Instagram)

class Meta:
    key = "meta"
    label = "Facebook Pages & Instagram"
    kinds = ("facebook_page", "instagram")
    scopes = ["pages_show_list", "pages_read_engagement", "pages_manage_engagement", "pages_read_user_content",
              "instagram_basic", "instagram_manage_comments", "business_management"]
    env_vars = ("META_APP_ID", "META_APP_SECRET")

    @property
    def graph(self):
        return f"https://graph.facebook.com/{config.env('META_GRAPH_VERSION', 'v23.0')}"

    def authorize_url(self, state, verifier, redirect_uri):
        ver = config.env("META_GRAPH_VERSION", "v23.0")
        return f"https://www.facebook.com/{ver}/dialog/oauth?" + urllib.parse.urlencode({
            "client_id": config.env("META_APP_ID"), "redirect_uri": redirect_uri, "state": state,
            "scope": ",".join(self.scopes), "response_type": "code"})

    def exchange(self, code, verifier, redirect_uri):
        app_id, secret = config.env("META_APP_ID"), config.env("META_APP_SECRET")
        short, _ = http("GET", f"{self.graph}/oauth/access_token", params={
            "client_id": app_id, "client_secret": secret, "redirect_uri": redirect_uri, "code": code})
        long, _ = http("GET", f"{self.graph}/oauth/access_token", params={
            "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret,
            "fb_exchange_token": short["access_token"]})
        pages, _ = http("GET", f"{self.graph}/me/accounts", params={
            "fields": "id,name,access_token,instagram_business_account{id,username,name}", "limit": 100,
            "access_token": long["access_token"]})
        accounts = []
        for p in pages.get("data", []):
            # Page tokens derived from a long-lived user token don't expire.
            accounts.append({"kind": "facebook_page", "external_id": p["id"], "name": p["name"],
                             "access_token": p["access_token"], "scopes": ",".join(self.scopes)})
            ig = p.get("instagram_business_account")
            if ig:
                accounts.append({"kind": "instagram", "external_id": ig["id"], "name": ig.get("name") or ig.get("username"),
                                 "username": ig.get("username"), "parent_id": p["id"],
                                 "access_token": p["access_token"], "scopes": ",".join(self.scopes)})
        if not accounts:
            raise ApiError("Meta returned no Facebook Pages. Make sure you selected your Pages in the Facebook dialog "
                           "and that you're an admin of them.")
        return accounts

    def check(self, a):
        fields = "id,username" if a["kind"] == "instagram" else "id,name"
        http("GET", f"{self.graph}/{a['external_id']}", params={"fields": fields, "access_token": a["access_token"]})

    def can_detect(self, a):
        return True

    poll_seconds = 60  # Page/IG rate limits comfortably allow one check a minute per task

    def recent_posts(self, a, since, until):
        tok = a["access_token"]
        if a["kind"] == "facebook_page":
            data, _ = http("GET", f"{self.graph}/{a['external_id']}/published_posts", params={
                "fields": "id,created_time,permalink_url,message,full_picture", "since": int(since.timestamp()),
                "until": int(until.timestamp()), "limit": 25, "access_token": tok})
            return [{"id": p["id"], "url": p.get("permalink_url"), "created": iso(parse_iso(p["created_time"])),
                     "text": p.get("message"), "image": p.get("full_picture")} for p in data.get("data", [])]
        data, _ = http("GET", f"{self.graph}/{a['external_id']}/media", params={
            "fields": "id,timestamp,permalink,caption,media_type,media_url,thumbnail_url", "limit": 25, "access_token": tok})
        out = []
        for m in data.get("data", []):
            created = parse_iso(m["timestamp"])
            if since <= created <= until:
                image = m.get("thumbnail_url") or (m.get("media_url") if m.get("media_type") != "VIDEO" else None)
                out.append({"id": m["id"], "url": m.get("permalink"), "created": iso(created), "text": m.get("caption"),
                            "image": image})
        return out

    def resolve_url(self, a, url):
        """Match a pasted URL against the account's recent posts (Meta post IDs can't be read from URLs)."""
        now = utcnow()
        posts = self.recent_posts(a, now - timedelta(days=30), now)
        key = _meta_url_key(url)
        for p in posts:
            if p["url"] and _meta_url_key(p["url"]) == key:
                return p
        raise ApiError("That URL wasn't found among this account's posts from the last 30 days. "
                       "Check you pasted the post's own link (Share → Copy link) for the connected account.")

    def find_existing_comment(self, a, post_id, text):
        if a["kind"] == "facebook_page":
            data, _ = http("GET", f"{self.graph}/{post_id}/comments", params={
                "fields": "id,message,from", "limit": 100, "access_token": a["access_token"]})
            for c in data.get("data", []):
                if (c.get("from") or {}).get("id") == a["external_id"] and contains_link(c.get("message"), text):
                    return c["id"]
            return None
        data, _ = http("GET", f"{self.graph}/{post_id}/comments", params={
            "fields": "id,text,username", "limit": 100, "access_token": a["access_token"]})
        for c in data.get("data", []):
            if c.get("username") == a.get("username") and contains_link(c.get("text"), text):
                return c["id"]
        return None

    def comment(self, a, post_id, text):
        data, _ = http("POST", f"{self.graph}/{post_id}/comments", form={"message": text, "access_token": a["access_token"]})
        return data["id"]


def _meta_url_key(url):
    """Normalise FB/IG post URLs so a pasted link matches the API permalink."""
    u = urllib.parse.urlparse(url.strip())
    m = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", u.path)
    if m:  # Instagram shortcode
        return "ig:" + m.group(1)
    q = urllib.parse.parse_qs(u.query)
    for k in ("story_fbid", "fbid"):
        if k in q:
            return "fb:" + q[k][0]
    m = re.search(r"/(?:posts|videos|photos)/(?:[^/]+/)?([A-Za-z0-9]+)/?$", u.path.rstrip("/") + "/")
    if m:
        return "fb:" + m.group(1)
    return (u.netloc.replace("www.", "").replace("m.", "") + u.path).rstrip("/")


# ====================================================================== LinkedIn

class LinkedIn:
    key = "linkedin"
    label = "LinkedIn (profiles & company pages)"
    kinds = ("linkedin_person", "linkedin_org")
    env_vars = ("LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET")
    API = "https://api.linkedin.com"

    @property
    def orgs_enabled(self):
        return config.env("LINKEDIN_ENABLE_ORGANIZATIONS") == "1"

    @property
    def scopes(self):
        s = ["openid", "profile", "w_member_social"]
        if self.orgs_enabled:  # only after LinkedIn approves the Community Management API
            s += ["r_organization_social", "w_organization_social", "rw_organization_admin"]
        return s

    def _headers(self, a):
        return {"Authorization": f"Bearer {a['access_token']}", "X-Restli-Protocol-Version": "2.0.0",
                "LinkedIn-Version": config.env("LINKEDIN_API_VERSION", "202509")}

    def authorize_url(self, state, verifier, redirect_uri):
        return "https://www.linkedin.com/oauth/v2/authorization?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": config.env("LINKEDIN_CLIENT_ID"), "redirect_uri": redirect_uri,
            "state": state, "scope": " ".join(self.scopes)})

    def exchange(self, code, verifier, redirect_uri):
        tok, _ = http("POST", "https://www.linkedin.com/oauth/v2/accessToken", form={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": config.env("LINKEDIN_CLIENT_ID"), "client_secret": config.env("LINKEDIN_CLIENT_SECRET")})
        base = {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token"),
                "token_expires_at": iso(utcnow() + timedelta(seconds=int(tok.get("expires_in", 5184000)))),
                "scopes": tok.get("scope") or " ".join(self.scopes)}
        me, _ = http("GET", f"{self.API}/v2/userinfo", headers={"Authorization": f"Bearer {tok['access_token']}"})
        accounts = [{**base, "kind": "linkedin_person", "external_id": me["sub"], "name": me.get("name") or "LinkedIn member"}]
        if self.orgs_enabled:
            acc = {"access_token": tok["access_token"]}
            acls, _ = http("GET", f"{self.API}/rest/organizationAcls", headers=self._headers(acc),
                           params={"q": "roleAssignee", "role": "ADMINISTRATOR", "state": "APPROVED"})
            for el in acls.get("elements", []):
                org_id = el["organization"].rsplit(":", 1)[-1]
                org, _ = http("GET", f"{self.API}/rest/organizations/{org_id}", headers=self._headers(acc))
                accounts.append({**base, "kind": "linkedin_org", "external_id": org_id,
                                 "name": org.get("localizedName") or f"Organization {org_id}"})
        return accounts

    def refresh(self, a):
        if not a.get("refresh_token"):
            return None
        tok, _ = http("POST", "https://www.linkedin.com/oauth/v2/accessToken", form={
            "grant_type": "refresh_token", "refresh_token": a["refresh_token"],
            "client_id": config.env("LINKEDIN_CLIENT_ID"), "client_secret": config.env("LINKEDIN_CLIENT_SECRET")})
        return {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token") or a["refresh_token"],
                "token_expires_at": iso(utcnow() + timedelta(seconds=int(tok.get("expires_in", 5184000))))}

    def check(self, a):
        if a["kind"] == "linkedin_person":
            http("GET", f"{self.API}/v2/userinfo", headers={"Authorization": f"Bearer {a['access_token']}"})
        else:
            http("GET", f"{self.API}/rest/organizations/{a['external_id']}", headers=self._headers(a))

    def actor(self, a):
        return f"urn:li:person:{a['external_id']}" if a["kind"] == "linkedin_person" else f"urn:li:organization:{a['external_id']}"

    poll_seconds = 120  # LinkedIn's daily per-app limits are modest

    def can_detect(self, a):
        # Listing a member's own posts needs r_member_social, which LinkedIn restricts to approved partners.
        return a["kind"] == "linkedin_org"

    def recent_posts(self, a, since, until):
        if a["kind"] != "linkedin_org":
            raise ApiError("LinkedIn doesn't let apps list personal-profile posts.", unsupported=True)
        data, _ = http("GET", f"{self.API}/rest/posts", headers=self._headers(a), params={
            "author": self.actor(a), "q": "author", "count": 20, "sortBy": "LAST_MODIFIED"})
        out = []
        for p in data.get("elements", []):
            ms = p.get("publishedAt") or p.get("createdAt")
            if not ms:
                continue
            created = datetime.fromtimestamp(ms / 1000, tz=UTC).replace(microsecond=0)
            if since <= created <= until:
                out.append({"id": p["id"], "url": f"https://www.linkedin.com/feed/update/{p['id']}/", "created": iso(created),
                            "text": p.get("commentary")})
        return out

    def resolve_url(self, a, url):
        m = re.search(r"urn:li:(activity|share|ugcPost):(\d+)", urllib.parse.unquote(url))
        if m:
            urn = f"urn:li:{m.group(1)}:{m.group(2)}"
        else:
            m = re.search(r"activity[-:](\d{10,})", url)
            if not m:
                raise ApiError("Couldn't read a LinkedIn post ID from that URL. Use the post's ⋯ menu → "
                               "“Copy link to post”.")
            urn = f"urn:li:activity:{m.group(1)}"
        # LinkedIn doesn't let apps read members' posts, so no preview is possible; the user confirms by URL.
        return {"id": urn, "url": f"https://www.linkedin.com/feed/update/{urn}/",
                "note": "LinkedIn doesn't allow apps to read personal posts, so no preview is available — open the link to check it."}

    def find_existing_comment(self, a, post_id, text):
        if a["kind"] != "linkedin_org":
            raise NotSupported()  # reading comments as a member needs a restricted permission
        data, _ = http("GET", f"{self.API}/rest/socialActions/{urllib.parse.quote(post_id, safe='')}/comments",
                       headers=self._headers(a))
        for c in data.get("elements", []):
            if c.get("actor") == self.actor(a) and contains_link((c.get("message") or {}).get("text"), text):
                return c.get("id") or c.get("$URN")
        return None

    def comment(self, a, post_id, text):
        data, headers = http("POST", f"{self.API}/rest/socialActions/{urllib.parse.quote(post_id, safe='')}/comments",
                             headers=self._headers(a),
                             json_body={"actor": self.actor(a), "object": post_id, "message": {"text": text}})
        return headers.get("x-restli-id") or data.get("id") or data.get("$URN") or "created"


# ====================================================================== X (Twitter)

class X:
    key = "x"
    label = "X (Twitter)"
    kinds = ("x",)
    scopes = ["tweet.read", "tweet.write", "users.read", "offline.access"]
    env_vars = ("X_CLIENT_ID",)
    API = "https://api.x.com/2"

    def _client_auth(self):
        cid, secret = config.env("X_CLIENT_ID"), config.env("X_CLIENT_SECRET")
        headers = {}
        if secret:  # confidential client
            headers["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
        return cid, headers

    def authorize_url(self, state, verifier, redirect_uri):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return "https://x.com/i/oauth2/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": config.env("X_CLIENT_ID"), "redirect_uri": redirect_uri,
            "scope": " ".join(self.scopes), "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})

    def exchange(self, code, verifier, redirect_uri):
        cid, headers = self._client_auth()
        tok, _ = http("POST", f"{self.API}/oauth2/token", headers=headers, form={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "code_verifier": verifier, "client_id": cid})
        me, _ = http("GET", f"{self.API}/users/me", headers={"Authorization": f"Bearer {tok['access_token']}"})
        u = me["data"]
        return [{"kind": "x", "external_id": u["id"], "name": u.get("name") or u["username"], "username": u["username"],
                 "access_token": tok["access_token"], "refresh_token": tok.get("refresh_token"),
                 "token_expires_at": iso(utcnow() + timedelta(seconds=int(tok.get("expires_in", 7200)))),
                 "scopes": tok.get("scope", " ".join(self.scopes))}]

    def refresh(self, a):
        if not a.get("refresh_token"):
            return None
        cid, headers = self._client_auth()
        tok, _ = http("POST", f"{self.API}/oauth2/token", headers=headers, form={
            "grant_type": "refresh_token", "refresh_token": a["refresh_token"], "client_id": cid})
        return {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token") or a["refresh_token"],
                "token_expires_at": iso(utcnow() + timedelta(seconds=int(tok.get("expires_in", 7200))))}

    def _h(self, a):
        return {"Authorization": f"Bearer {a['access_token']}"}

    def check(self, a):
        http("GET", f"{self.API}/users/me", headers=self._h(a))

    poll_seconds = 180  # timeline reads are tightly rate-limited on most X plans

    def can_detect(self, a):
        return True  # works only on API tiers that allow reading timelines; a 403 falls back to asking for the URL

    MEDIA = {"expansions": "attachments.media_keys,author_id", "media.fields": "preview_image_url,url",
             "tweet.fields": "created_at,text,author_id"}

    def _preview(self, a, t, includes):
        media = {m["media_key"]: m for m in (includes or {}).get("media", [])}
        keys = (t.get("attachments") or {}).get("media_keys") or []
        image = next((media[k].get("url") or media[k].get("preview_image_url") for k in keys if k in media), None)
        user = a.get("username") or "i"
        return {"id": t["id"], "url": f"https://x.com/{user}/status/{t['id']}", "created": t.get("created_at"),
                "text": t.get("text"), "image": image}

    def recent_posts(self, a, since, until):
        data, _ = http("GET", f"{self.API}/users/{a['external_id']}/tweets", headers=self._h(a), params={
            "start_time": iso(since), "end_time": iso(until), "exclude": "replies,retweets", "max_results": 10, **self.MEDIA})
        return [self._preview(a, t, data.get("includes")) for t in data.get("data", [])]

    def resolve_url(self, a, url):
        m = re.search(r"/status(?:es)?/(\d+)", url)
        if not m:
            raise ApiError("Couldn't read a post ID from that URL. It should look like https://x.com/name/status/123…")
        try:
            data, _ = http("GET", f"{self.API}/tweets/{m.group(1)}", headers=self._h(a), params=self.MEDIA)
        except ApiError as e:
            if e.auth or e.status == 404:
                raise
            # Plan doesn't allow reading posts: accept the URL, but say there's no preview.
            return {"id": m.group(1), "url": url.split("?")[0],
                    "note": "Your X API plan doesn't allow reading posts, so no preview is available — open the link to check it."}
        t = data["data"]
        if t.get("author_id") and t["author_id"] != a["external_id"]:
            raise ApiError(f"That post belongs to a different X account, not @{a.get('username')}. Paste a post from this account.")
        return self._preview(a, t, data.get("includes"))

    def find_existing_comment(self, a, post_id, text):
        raise NotSupported()  # would need the search API, which most tiers don't include

    def comment(self, a, post_id, text):
        data, _ = http("POST", f"{self.API}/tweets", headers=self._h(a),
                       json_body={"text": text, "reply": {"in_reply_to_tweet_id": post_id}})
        return data["data"]["id"]


PROVIDERS = {p.key: p for p in (Meta(), LinkedIn(), X())}
KIND_PROVIDER = {kind: p for p in PROVIDERS.values() for kind in p.kinds}
KIND_PLATFORM = {"facebook_page": "facebook", "instagram": "instagram", "linkedin_person": "linkedin",
                 "linkedin_org": "linkedin", "x": "x"}
KIND_LABEL = {"facebook_page": "Facebook Page", "instagram": "Instagram Professional", "linkedin_person": "LinkedIn profile",
              "linkedin_org": "LinkedIn company page", "x": "X account"}


def provider_info(redirect_base):
    """What the Connections page needs: which providers are configured and what's still missing."""
    out = []
    for p in PROVIDERS.values():
        missing = [v for v in p.env_vars if not config.env(v)]
        out.append({
            "key": p.key, "label": p.label, "configured": not missing, "missing": missing,
            "redirect_uri": f"{redirect_base}/api/social/callback/{p.key}",
            "scopes": p.scopes,
        })
    return out


def new_state():
    return secrets.token_urlsafe(32), secrets.token_urlsafe(48)
