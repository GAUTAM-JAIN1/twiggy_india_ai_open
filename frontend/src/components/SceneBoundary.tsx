"use client";
import { Component, type ReactNode } from "react";

export class SceneBoundary extends Component<{
  children: ReactNode;
  fallback: ReactNode;
}> {
  state = { supported: false, failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidMount() {
    try {
      const context = document.createElement("canvas").getContext("webgl2");
      if (context) {
        context.getExtension("WEBGL_lose_context")?.loseContext();
        this.setState({ supported: true });
      }
    } catch {
      this.setState({ failed: true });
    }
  }
  render() {
    return this.state.supported && !this.state.failed
      ? this.props.children
      : this.props.fallback;
  }
}
