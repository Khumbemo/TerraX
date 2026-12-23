import React from 'react';
import { reportError } from '@terrax/core/errorReport.ts';
import { isChunkError } from '../lib/chunks';

interface Props {
  children: React.ReactNode;
  /** Short name of the area this boundary protects, shown in the fallback. */
  area?: string;
  /** Render a compact inline fallback instead of a full-screen one. */
  inline?: boolean;
}

interface State {
  error: Error | null;
}

export default class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error(`TerraX: ${this.props.area ?? 'app'} crashed`, error, info.componentStack);
    reportError(error, `Render error (${this.props.area ?? 'app'})`);
  }

  reset = () => this.setState({ error: null });

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    // A part of the app could not be downloaded: the server was unreachable or has a newer version. Retrying in place
    // cannot help (the failed load is remembered), so offer a reload.
    if (isChunkError(error))
      return (
        <div className={this.props.inline ? 'error-panel' : 'error-screen'} role="alert">
          <div className="error-card">
            <h2>{this.props.area ? `${this.props.area} could not load` : 'TerraX could not load'}</h2>
            <p>The TerraX server could not be reached, or it was updated while this page was open. Reload to get the current version; your saved reports are not affected.</p>
            <div className="button-row">
              <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
                Reload TerraX
              </button>
            </div>
          </div>
        </div>
      );
    return (
      <div className={this.props.inline ? 'error-panel' : 'error-screen'} role="alert">
        <div className="error-card">
          <h2>{this.props.area ? `${this.props.area} stopped working` : 'TerraX stopped working'}</h2>
          <p>Something went wrong while showing this part of the app. Your saved reports are not affected.</p>
          <pre className="error-detail">{error.message}</pre>
          <div className="button-row">
            <button type="button" className="btn btn-primary" onClick={this.reset}>
              Try again
            </button>
            {!this.props.inline && (
              <button type="button" className="btn" onClick={() => window.location.reload()}>
                Reload TerraX
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }
}
