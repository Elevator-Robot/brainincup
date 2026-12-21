import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useChatScroll } from './useChatScroll';

let height = 1000;
let resize: () => void;
const disconnect = vi.fn();

function Chat({ conversation = 'one', desktop = true }) {
  const { scrollRef, contentRef, isAtBottom, scrollToLatest } = useChatScroll(conversation, desktop);
  return <><div ref={scrollRef} data-testid="scroll"><div ref={contentRef}><textarea aria-label="Nested control" /></div></div>
    {!isAtBottom && <button onClick={scrollToLatest}>Latest messages</button>}</>;
}

beforeEach(() => {
  vi.useFakeTimers();
  height = 1000;
  const positions = new WeakMap<HTMLElement, number>();
  vi.spyOn(HTMLElement.prototype, 'scrollTop', 'get').mockImplementation(function (this: HTMLElement) {
    return Math.min(positions.get(this) ?? 0, Math.max(0, height - 300));
  });
  vi.spyOn(HTMLElement.prototype, 'scrollTop', 'set').mockImplementation(function (this: HTMLElement, value: number) {
    positions.set(this, Math.max(0, Math.min(value, height - 300)));
  });
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() => height);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(300);
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { resize = callback; }
    observe() {}
    disconnect = disconnect;
  });
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 16));
  vi.stubGlobal('cancelAnimationFrame', window.clearTimeout);
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe('chat scroll anchoring', () => {
  it('follows streaming growth but respects a reader scrolling through history', () => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    expect(scroll.scrollTop).toBe(700);
    height = 1300;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(1000);
    scroll.scrollTop = 150;
    fireEvent.scroll(scroll);
    height = 1600;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(150);
    fireEvent.click(screen.getByRole('button', { name: 'Latest messages' }));
    expect(scroll.scrollTop).toBe(1300);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('reconnects on conversation/layout changes and cleans up pending frames', () => {
    const { rerender, unmount } = render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    scroll.scrollTop = 0;
    fireEvent.scroll(scroll);
    rerender(<Chat conversation="two" desktop={false} />);
    expect(scroll.scrollTop).toBe(700);
    act(() => resize());
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    expect(disconnect).toHaveBeenCalled();
  });

  it('keeps a reader in history across mobile/desktop layout switches', () => {
    const { rerender } = render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    scroll.scrollTop = 150;
    fireEvent.scroll(scroll);
    rerender(<Chat desktop={false} />);
    expect(scroll.scrollTop).toBe(150);
    expect(screen.getByRole('button', { name: 'Latest messages' })).toBeInTheDocument();
    height = 1600;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(150);
    rerender(<Chat conversation="another" />);
    expect(scroll.scrollTop).toBe(1300);
  });

  it('stays at the latest message when responsive reflow emits a native scroll', () => {
    vi.stubGlobal('innerWidth', 390);
    render(<Chat desktop={false} />);
    const scroll = screen.getByTestId('scroll');
    vi.stubGlobal('innerWidth', 844);
    // Text reflows and clamps the old scroll position before the workspace
    // finishes resizing. This scroll event must not release bottom-following.
    height = 600;
    scroll.scrollTop = 300;
    height = 650;
    fireEvent.scroll(scroll);
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(350);
    expect(screen.queryByRole('button', { name: 'Latest messages' })).not.toBeInTheDocument();
  });

  it('releases on a small upward gesture before a pending streaming update can pull it back', () => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    act(() => resize());
    fireEvent.wheel(scroll, { deltaY: -1 });
    scroll.scrollTop = 699;
    fireEvent.scroll(scroll);
    height = 1200;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(699);
    expect(screen.getByRole('button', { name: 'Latest messages' })).toBeInTheDocument();
    fireEvent.wheel(scroll, { deltaY: 100 });
    scroll.scrollTop = 900;
    fireEvent.scroll(scroll);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    height = 1400;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(1100);
  });

  it.each([
    { boundary: 'top', top: 0, deltaY: -160 },
    { boundary: 'bottom', top: 700, deltaY: 160 },
  ])('keeps the viewport fixed when a wheel scroll reaches the $boundary', ({ top, deltaY }) => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    scroll.scrollTop = top;
    fireEvent.scroll(scroll);
    fireEvent.wheel(scroll, { deltaY });
    act(() => vi.advanceTimersByTime(16));
    expect(scroll.style.translate).toBe('');
    expect(scroll.scrollTop).toBe(top);
  });

  it('keeps the top fixed after touch and keyboard scrolling and leaves nested inputs alone', () => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    fireEvent.wheel(screen.getByRole('textbox'), { deltaY: -100 });
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    fireEvent.keyDown(scroll, { key: 'PageUp' });
    scroll.scrollTop = 0;
    fireEvent.scroll(scroll);
    fireEvent.touchStart(scroll, { touches: [{ clientX: 30, clientY: 50 }] });
    fireEvent.touchMove(scroll, { touches: [{ clientX: 30, clientY: 150 }] });
    act(() => vi.advanceTimersByTime(16));
    expect(scroll.style.translate).toBe('');
    expect(scroll.scrollTop).toBe(0);
    fireEvent.touchEnd(scroll);
    expect(screen.getByRole('button', { name: 'Latest messages' })).toBeInTheDocument();
  });

  it('lets a touch gesture move away from the latest message during streaming', () => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    fireEvent.touchStart(scroll, { touches: [{ clientX: 30, clientY: 50 }] });
    fireEvent.touchMove(scroll, { touches: [{ clientX: 30, clientY: 70 }] });
    scroll.scrollTop = 680;
    fireEvent.scroll(scroll);
    height = 1200;
    act(() => { resize(); vi.advanceTimersByTime(16); });
    expect(scroll.scrollTop).toBe(680);
    expect(screen.getByRole('button', { name: 'Latest messages' })).toBeInTheDocument();
  });

  it('ignores pinch-zoom and horizontal gestures', () => {
    render(<Chat />);
    const scroll = screen.getByTestId('scroll');
    fireEvent.wheel(scroll, { deltaY: -100, ctrlKey: true });
    fireEvent.wheel(scroll, { deltaY: -1, deltaX: 100 });
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    fireEvent.wheel(scroll, { deltaY: 160 });
    act(() => vi.advanceTimersByTime(100));
    expect(scroll.style.translate).toBe('');
    fireEvent.wheel(scroll, { deltaY: -10 });
    expect(screen.getByRole('button', { name: 'Latest messages' })).toBeInTheDocument();
  });
});
