const feedbackPolicy = (() => {
  const scopes = Object.freeze({
    focused: '5,000–20,000 tokens',
    workflow: '20,000–70,000 tokens',
    broad: '70,000–200,000+ tokens'
  });
  const kinds = Object.freeze({ bug: 'bug', feature: 'enhancement' });
  const operations = Object.freeze(['import', 'replace Rhino model', 'render drawing', 'export', 'save project']);
  return Object.freeze({
    scopes, kinds, operations,
    maxScreenshots: 4, maxImageBytes: 2 * 1024 * 1024, maxDescription: 5000, maxSteps: 2500, maxTitle: 110
  });
})();

if (typeof module !== 'undefined') module.exports = feedbackPolicy;
