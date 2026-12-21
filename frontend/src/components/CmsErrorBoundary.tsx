import React from "react";

interface CmsErrorBoundaryState {
  hasError: boolean;
}

/**
 * Top-level UI boundary preventing React runtime failures from exposing tracebacks,
 * internal component details, or error strings on the main frontend.
 */
export class CmsErrorBoundary extends React.Component<
  { children: React.ReactNode },
  CmsErrorBoundaryState
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): CmsErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(): void {
    // Deliberately suppress printing stack traces or internal state to browser console
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="cms-gate-wrapper">
          <div className="cms-gate-box p-4 text-center">
            <h2 className="h5 mb-2">Unable to Display Page</h2>
            <p className="small text-muted mb-3">
              Something went wrong while loading this screen. Please reload to continue.
            </p>
            <button
              type="button"
              className="btn cms-btn cms-btn-primary"
              onClick={() => window.location.reload()}
            >
              Reload Page
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
