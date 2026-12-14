const violations = [];
document.addEventListener('securitypolicyviolation', e => {
  violations.push({ directive: e.effectiveDirective, blocked: e.blockedURI, file: e.sourceFile, line: e.lineNumber });
  document.getElementById('probe').textContent = JSON.stringify({ violations });
});
setTimeout(() => { document.getElementById('probe').textContent = JSON.stringify({ violations }); }, 1000);
