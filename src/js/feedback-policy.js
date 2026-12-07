const feedbackPolicy = (() => {
  const scopes = Object.freeze({
    focused: 'One specific issue',
    workflow: 'Part of a workflow',
    broad: 'Several workflows or core drawing behavior'
  });
  const kinds = Object.freeze({ bug: 'bug', feature: 'enhancement' });
  const operations = Object.freeze(['import', 'replace Rhino model', 'render drawing', 'export', 'save project']);
  return Object.freeze({
    scopes, kinds, operations,
    maxScreenshots: 4, maxImageBytes: 2 * 1024 * 1024, maxDescription: 5000, maxSteps: 2500, maxTitle: 110
  });
})();

if (typeof module !== 'undefined') module.exports = feedbackPolicy;
