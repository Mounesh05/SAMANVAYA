import React from 'react';
import { LogoMark } from './LogoMark';

export class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, at: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error, at: new Date() };
  }

  componentDidCatch(error, errorInfo) {
    console.error('ErrorBoundary caught:', error, errorInfo);
  }

  render() {
    if (!this.state.hasError) return this.props.children;

    const time = this.state.at?.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    return (
      <main className="crash-page">
        <div className="crash-card" role="alert">
          <span className="crash-mark"><LogoMark size={22} /></span>
          <h1>This page stopped working</h1>
          <p>
            Something in the app failed while showing this page. Anything you already saved is safe on the server;
            unsaved changes on this page may be lost.
          </p>
          <div className="crash-actions">
            <button type="button" className="button btn-primary crash-btn" onClick={() => window.location.reload()}>
              Reload page
            </button>
            <a className="crash-link" href="/">Go to my dashboard</a>
          </div>
          <p className="crash-meta">If it keeps happening, tell your administrator it happened at {time}.</p>
        </div>
      </main>
    );
  }
}
