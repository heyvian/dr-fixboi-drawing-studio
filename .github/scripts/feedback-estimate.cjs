const { readFile } = require('node:fs/promises');
const { scopes } = require('../../src/js/feedback-policy.js');

const estimates = new Map([
  [scopes.focused, '5,000–20,000 tokens'],
  [scopes.workflow, '20,000–70,000 tokens'],
  [scopes.broad, '70,000–200,000+ tokens']
]);

async function graphql(query, variables) {
  const response = await fetch('https://api.github.com/graphql', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${process.env.STUDIO_TRIAGE_PROJECT_TOKEN}`,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({ query, variables }),
    redirect: 'error',
    signal: AbortSignal.timeout(20_000)
  });
  const result = await response.json();
  if (!response.ok || result.errors?.length) throw Error('GitHub could not update the private triage project.');
  return result.data;
}

async function main() {
  const event = JSON.parse(await readFile(process.env.GITHUB_EVENT_PATH, 'utf8'));
  const issue = event.issue;
  const scope = /^## Estimated scope\r?\n\r?\n([^\r\n]+)$/m.exec(issue?.body ?? '')?.[1];
  const estimate = estimates.get(scope);
  if (!estimate) return;
  const projectId = process.env.STUDIO_TRIAGE_PROJECT_ID;
  const { node: project } = await graphql(`query ($project: ID!) {
    node(id: $project) {
      ... on ProjectV2 {
        public viewerCanUpdate owner { ... on User { login } }
        field(name: "Codex estimate") { ... on ProjectV2Field { id dataType } }
      }
    }
  }`, { project: projectId });
  if (project?.public !== false || !project.viewerCanUpdate || project.owner.login !== event.repository.owner.login)
    throw Error('The estimate requires an editable private project owned by the repository owner.');

  let field = project.field;
  if (!field) {
    const { createProjectV2Field } = await graphql(`mutation ($project: ID!) {
      createProjectV2Field(input: {projectId: $project, dataType: TEXT, name: "Codex estimate"}) {
        projectV2Field { ... on ProjectV2Field { id dataType } }
      }
    }`, { project: projectId });
    field = createProjectV2Field.projectV2Field;
  }
  if (field?.dataType !== 'TEXT') throw Error('The Codex estimate project field must be a text field.');
  const { addProjectV2ItemById } = await graphql(`mutation ($project: ID!, $issue: ID!) {
    addProjectV2ItemById(input: {projectId: $project, contentId: $issue}) { item { id } }
  }`, { project: projectId, issue: issue.node_id });
  await graphql(`mutation ($project: ID!, $item: ID!, $field: ID!, $estimate: String!) {
    updateProjectV2ItemFieldValue(input: {
      projectId: $project, itemId: $item, fieldId: $field, value: {text: $estimate}
    }) { projectV2Item { id } }
  }`, { project: projectId, item: addProjectV2ItemById.item.id, field: field.id, estimate });
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
