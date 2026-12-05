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
// "recheck" to run it again.

const PHRASE = "I have read the CLA and I agree to it.";
const BRANCH = "cla-signatures";
const FILE = "signatures.json";
const STATUS = "CLA";
const MARKER = "<!-- cla-check -->";

const normalise = (text) =>
  (text || "").trim().replace(/\s+/g, " ").replace(/\.$/, "").toLowerCase();

const isSignature = (body) => normalise(body) === normalise(PHRASE);

const isBot = (user) => !user || user.type === "Bot" || user.login.endsWith("[bot]");

module.exports = async ({ github, context, core }) => {
  const { owner, repo } = context.repo;
  const number = await pullRequestNumber(github, context);
  if (!number) {
    core.info("No open pull request for this run, nothing to check");
    return;
  }
  const { data: pr } = await github.rest.pulls.get({ owner, repo, pull_number: number });
  if (pr.state !== "open" || isBot(pr.user)) {
    core.info(`#${number}: closed or opened by a bot, nothing to check`);
    return;
  }

  const { data: repoInfo } = await github.rest.repos.get({ owner, repo });
  const claUrl = `https://github.com/${owner}/${repo}/blob/${repoInfo.default_branch}/CLA.md`;
  const setStatus = (state, description) =>
    github.rest.repos.createCommitStatus({
      owner, repo, sha: pr.head.sha, state, context: STATUS, description, target_url: claUrl,
    });

  const files = await github.paginate(github.rest.pulls.listFiles, {
    owner, repo, pull_number: number, per_page: 100,
  });
  const touchesIos = files.some(
    (f) => f.filename.startsWith("ios/") || (f.previous_filename || "").startsWith("ios/"),
  );
  if (!touchesIos) {
    await setStatus("success", "No changes under ios/, so no CLA needed");
    return;
  }

  // Everyone who wrote part of it: the pull request's author and every commit
  // author. The repository owner holds the rights already.
  const contributors = new Map();
  const unlinked = [];
  const add = (user) => {
    if (!isBot(user) && user.login !== owner) contributors.set(user.id, user.login);
  };
  add(pr.user);
  const commits = await github.paginate(github.rest.pulls.listCommits, {
    owner, repo, pull_number: number, per_page: 100,
  });
  for (const c of commits) {
    if (c.author) add(c.author);
    else unlinked.push(c.sha.slice(0, 7));
  }

  const { list: signatures } = await readSignatures(github, owner, repo);
  const signed = new Set(signatures.map((s) => s.id));

  // A signature in this very comment counts once it's recorded.
  const comment = context.payload.comment;
  if (
    context.eventName === "issue_comment" &&
    comment &&
    isSignature(comment.body) &&
    contributors.has(comment.user.id) &&
    !signed.has(comment.user.id)
  ) {
    const { data: cla } = await github.rest.repos.getContent({
      owner, repo, path: "CLA.md", ref: repoInfo.default_branch,
    });
    await recordSignature(github, owner, repo, repoInfo.default_branch, {
      login: comment.user.login,
      id: comment.user.id,
      signed_at: comment.created_at,
      pull_request: number,
      comment: comment.html_url,
      cla_blob: cla.sha,
    });
    signed.add(comment.user.id);
  }

  const missing = [...contributors].filter(([id]) => !signed.has(id)).map(([, login]) => login);
  const allSigned = missing.length === 0 && unlinked.length === 0;

  await setStatus(
    allSigned ? "success" : "failure",
    allSigned ? "Everyone has agreed to the CLA" : "Waiting for the CLA to be agreed",
  );
  await updateComment(github, owner, repo, number, claUrl, missing, unlinked, allSigned);
};

// A comment carries its pull request. A workflow_run from a fork has an empty
// pull_requests list, so find the open pull request by its head branch instead.
async function pullRequestNumber(github, context) {
  const { owner, repo } = context.repo;
  const { issue, workflow_run: run } = context.payload;
  if (issue) return issue.number;
  if (!run?.head_repository) return undefined;
  const { data: prs } = await github.rest.pulls.list({
    owner, repo, state: "open", head: `${run.head_repository.owner.login}:${run.head_branch}`,
  });
  return prs[0]?.number;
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

async function updateComment(github, owner, repo, number, claUrl, missing, unlinked, allSigned) {
  const comments = await github.paginate(github.rest.issues.listComments, {
    owner, repo, issue_number: number, per_page: 100,
  });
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
