import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';

if (typeof HTMLElement !== 'undefined' && !Object.hasOwn(HTMLElement.prototype, 'focusGroup')) {
  import('@microsoft/focusgroup-polyfill')
    .then((mod: Record<string, unknown>) => {
      const fn = mod.polyfill ?? mod.default;
      if (typeof fn === 'function') fn();
    })
    .catch(() => {
      // Graceful fallback if polyfill signature varies
    });
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
