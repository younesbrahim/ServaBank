'use strict';

// Kept as a same-origin external script so the receipt page complies with the
// application's script-src 'self' Content Security Policy.
document.addEventListener('DOMContentLoaded', () => {
  const printButton = document.getElementById('print-receipt');
  if (printButton) {
    printButton.addEventListener('click', () => window.print());
  }
});
