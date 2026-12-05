// The CLA check for pull requests that touch ios/ (see CLA.md and
// .github/workflows/cla.yml). Run by actions/github-script, which passes in
// `github` (an authenticated Octokit), `context` and `core`.
//
// It never reads the pull request's code, only its file list, its commits and
// its comments through the API, because it runs with a write token on
// pull requests from forks. It's started by a comment, or by cla-request.yml
// finishing on a push (workflow_run).
//
// Signatures are a JSON list on the `cla-signatures` branch, matched on the
// GitHub user id so a renamed account stays signed. A contributor signs by
// commenting PHRASE on a pull request they're part of; anyone can comment
// "recheck" to run it again. Every run looks through all the pull request's
// comments for signatures, so one whose run was cancelled by a newer run on the
// same pull request still counts.

const PHRASE = "I have read the CLA and I agree to it.";
const BRANCH = "cla-signatures";
const FILE = "signatures.json";
const STATUS = "CLA";
const MARKER = "<!-- cla-check -->";

const normalise = (text) =>
  (text || "").trim().replace(/\s+/g, " ").replace(/\.$/, "").toLowerCase();

const isSignature = (body) => normalise(body) === normalise(PHRASE);

const isBot = (user) => !user || user.type === "Bot" || user.login.endsWith("[bot]");

// The check for one pull request. cla.yml runs it once per number that
// pullRequestNumbers found, one run at a time for each pull request.
module.exports = async ({ github, context, core, number }) => {
  const { owner, repo } = context.repo;
  const { data: pr } = await github.rest.pulls.get({ owner, repo, pull_number: number });
  if (pr.state !== "open" || isBot(pr.user)) {
    core.info(`#${number}: closed or opened by a bot, nothing to check`);
    return;
  }

  const { data: repoInfo } = await github.rest.repos.get({ owner, repo });
  const claUrl = `https://github.com/${owner}/${repo}/blob/${repoInfo.default_branch}/CLA.md`;

  // The status belongs to the commit, and every open pull request from the
  // same branch (one per base) shares it. So each run checks all of them and
  // they all write the same answer, whichever finishes last.
  const checks = [];
  for (const p of await sameHead(github, owner, repo, pr)) {
    checks.push({ pr: p, ...(await requirements(github, owner, repo, p)) });
  }

  const { list: signatures } = await readSignatures(github, owner, repo);
  const signed = new Set(signatures.map((s) => s.id));

  // Signatures in those pull requests' comments that aren't recorded yet, the
  // first one from each contributor.
  const newSignatures = new Map();
  for (const c of checks.filter((c) => c.touchesIos)) {
    for (const comment of c.comments) {
      const id = comment.user?.id;
      if (c.contributors.has(id) && !signed.has(id) && !newSignatures.has(id) && isSignature(comment.body)) {
        newSignatures.set(id, { comment, number: c.pr.number });
      }
    }
  }
  if (newSignatures.size) {
    const { data: cla } = await github.rest.repos.getContent({
      owner, repo, path: "CLA.md", ref: repoInfo.default_branch,
    });
    for (const [id, { comment, number: signedOn }] of newSignatures) {
      await recordSignature(github, owner, repo, repoInfo.default_branch, {
        login: comment.user.login,
        id,
        signed_at: comment.created_at,
        pull_request: signedOn,
        comment: comment.html_url,
        cla_blob: cla.sha,
      });
      signed.add(id);
    }
  }

  for (const c of checks.filter((c) => c.touchesIos)) {
    c.missing = [...c.contributors].filter(([id]) => !signed.has(id)).map(([, login]) => login);
    c.allSigned = c.missing.length === 0 && c.unlinked.length === 0;
  }
  const [state, description] = checks.every((c) => !c.touchesIos)
    ? ["success", "No changes under ios/, so no CLA needed"]
    : checks.every((c) => !c.touchesIos || c.allSigned)
      ? ["success", "Everyone has agreed to the CLA"]
      : ["failure", "Waiting for the CLA to be agreed"];
  await github.rest.repos.createCommitStatus({
    owner, repo, sha: pr.head.sha, state, context: STATUS, description, target_url: claUrl,
  });

  const self = checks.find((c) => c.pr.number === number);
  if (self?.touchesIos) {
    await updateComment(
      github, owner, repo, number, self.comments, claUrl, self.missing, self.unlinked, self.allSigned,
    );
  }
};

// Open pull requests from the same branch at the same commit, this one
// included.
async function sameHead(github, owner, repo, pr) {
  if (!pr.head.repo) return [pr];
  const prs = await github.paginate(github.rest.pulls.list, {
    owner, repo, state: "open", head: `${pr.head.repo.owner.login}:${pr.head.ref}`, per_page: 100,
  });
  const same = prs.filter((p) => p.head.sha === pr.head.sha && p.number !== pr.number);
  return [pr, ...same];
}

// What one pull request needs: whether it touches ios/, everyone who wrote
// part of it (its author and every commit author; the repository owner holds
// the rights already), commits not linked to an account, and its comments.
async function requirements(github, owner, repo, pr) {
  const files = await github.paginate(github.rest.pulls.listFiles, {
    owner, repo, pull_number: pr.number, per_page: 100,
  });
  const touchesIos = files.some(
    (f) => f.filename.startsWith("ios/") || (f.previous_filename || "").startsWith("ios/"),
  );
  if (!touchesIos) return { touchesIos };

  const contributors = new Map();
  const unlinked = [];
  const add = (user) => {
    if (!isBot(user) && user.login !== owner) contributors.set(user.id, user.login);
  };
  add(pr.user);
  const commits = await github.paginate(github.rest.pulls.listCommits, {
    owner, repo, pull_number: pr.number, per_page: 100,
  });
  for (const c of commits) {
    if (c.author) add(c.author);
    else unlinked.push(c.sha.slice(0, 7));
  }
  const comments = await github.paginate(github.rest.issues.listComments, {
    owner, repo, issue_number: pr.number, per_page: 100,
  });
  return { touchesIos, contributors, unlinked, comments };
}

// The pull requests a run is for. A comment carries its own. A workflow_run
// from a fork has an empty pull_requests list, so look for open pull requests
// whose head is the run's commit; a branch can be open against more than one
// base, so every match is checked. One whose head has moved on since is left
// to the newer push's run.
async function pullRequestNumbers(github, context) {
  const { owner, repo } = context.repo;
  const { issue, workflow_run: run } = context.payload;
  if (issue) return [issue.number];
  if (!run) return [];
  const linked = (run.pull_requests || [])
    .filter((p) => p.head.sha === run.head_sha && p.base.repo.id === context.payload.repository.id)
    .map((p) => p.number);
  if (linked.length) return linked;
  if (!run.head_repository) return [];
  const prs = await github.paginate(github.rest.pulls.list, {
    owner, repo, state: "open", head: `${run.head_repository.owner.login}:${run.head_branch}`, per_page: 100,
  });
  return prs.filter((p) => p.head.sha === run.head_sha).map((p) => p.number);
}

async function readSignatures(github, owner, repo) {
  try {
    const { data } = await github.rest.repos.getContent({ owner, repo, path: FILE, ref: BRANCH });
    return { list: JSON.parse(Buffer.from(data.content, "base64").toString("utf8")), sha: data.sha };
  } catch (error) {
    if (error.status === 404) return { list: [], sha: undefined };
    throw error;
  }
}

async function recordSignature(github, owner, repo, defaultBranch, signature) {
  try {
    await github.rest.repos.getBranch({ owner, repo, branch: BRANCH });
  } catch (error) {
    if (error.status !== 404) throw error;
    const { data: head } = await github.rest.git.getRef({ owner, repo, ref: `heads/${defaultBranch}` });
    await github.rest.git.createRef({ owner, repo, ref: `refs/heads/${BRANCH}`, sha: head.object.sha });
  }
  // Two signatures at once can race on the file's sha; the loser rereads.
  for (let attempt = 1; ; attempt++) {
    const { list, sha } = await readSignatures(github, owner, repo);
    if (list.some((s) => s.id === signature.id)) return;
    list.push(signature);
    try {
      await github.rest.repos.createOrUpdateFileContents({
        owner, repo, branch: BRANCH, path: FILE, sha,
        message: `CLA: @${signature.login} agreed on #${signature.pull_request}`,
        content: Buffer.from(`${JSON.stringify(list, null, 2)}\n`).toString("base64"),
      });
      return;
    } catch (error) {
      if (attempt >= 3 || ![409, 422].includes(error.status)) throw error;
    }
  }
}

async function updateComment(github, owner, repo, number, comments, claUrl, missing, unlinked, allSigned) {
  const existing = comments.find((c) => isBot(c.user) && (c.body || "").includes(MARKER));

  let body;
  if (allSigned) {
    // Someone who signed on an earlier pull request needs no comment at all.
    if (!existing) return;
    body = `${MARKER}\nThanks, everyone on this pull request has agreed to the [CLA](${claUrl}).`;
  } else {
    const lines = [
      MARKER,
      "The iPhone app (everything under `ios/`) has its own licence so it can go on the App Store. " +
        `Before a change there can be merged, everyone who wrote part of it needs to agree to the [contributor licence agreement](${claUrl}). ` +
        "You keep your copyright. It gives Marcus permission to ship your code in the app.",
    ];
    if (missing.length) {
      lines.push(
        "",
        `Still to agree: ${missing.map((login) => `@${login}`).join(", ")}`,
        "",
        "To agree, reply to this pull request with exactly:",
        "",
        `> ${PHRASE}`,
      );
    }
    if (unlinked.length) {
      lines.push(
        "",
        `${unlinked.length === 1 ? "Commit" : "Commits"} ${unlinked.join(", ")} ` +
          `${unlinked.length === 1 ? "isn't" : "aren't"} linked to a GitHub account, so I can't tell who wrote ` +
          `${unlinked.length === 1 ? "it" : "them"}. Add the commit email to your GitHub account, or redo ` +
          `${unlinked.length === 1 ? "it" : "them"} with an email that is, then comment \`recheck\`.`,
      );
    }
    body = lines.join("\n");
  }

  if (existing) {
    if (existing.body !== body) {
      await github.rest.issues.updateComment({ owner, repo, comment_id: existing.id, body });
    }
  } else {
    await github.rest.issues.createComment({ owner, repo, issue_number: number, body });
  }
}

module.exports.isSignature = isSignature;
module.exports.pullRequestNumbers = pullRequestNumbers;
