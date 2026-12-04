import { createContext, useContext, useEffect, useMemo, useRef } from 'react';
import { Animated, Dimensions, Easing, PanResponder, type NativeScrollEvent, type NativeSyntheticEvent } from 'react-native';

// Half sheets close with a swipe down, as well as a tap above them (Tommy, 2026-12-04).
// The drag works from anywhere on the sheet. A list inside only hands the drag over once it's scrolled to the top,
// so scrolling the list still scrolls. Spread `handlers` and add `style` on the sheet (an Animated.View), and spread `scroll` on its ScrollView.
type ScrollProps = { onScroll: (e: NativeSyntheticEvent<NativeScrollEvent>) => void; scrollEventThrottle: number };

export function useSwipeClose(open: boolean, onClose: () => void) {
  const drop = useRef(new Animated.Value(0)).current;
  const atTop = useRef(true);
  const close = useRef(onClose);
  close.current = onClose;

  // A fresh sheet starts in place, at the top of its list.
  useEffect(() => {
    if (open) {
      drop.setValue(0);
      atTop.current = true;
    }
  }, [open, drop]);

  const pan = useMemo(() => PanResponder.create({
    onMoveShouldSetPanResponderCapture: (_, g) => atTop.current && g.dy > 8 && g.dy > Math.abs(g.dx) * 1.5,
    onPanResponderTerminationRequest: () => false,
    onPanResponderMove: (_, g) => drop.setValue(Math.max(0, g.dy)),
    onPanResponderRelease: (_, g) => {
      if (g.dy > 110 || (g.vy > 0.7 && g.dy > 20)) {
        Animated.timing(drop, { toValue: Dimensions.get('window').height, duration: 200, easing: Easing.in(Easing.quad), useNativeDriver: true })
          .start(() => close.current());
      } else {
        Animated.spring(drop, { toValue: 0, stiffness: 260, damping: 26, mass: 1, useNativeDriver: true }).start();
      }
    },
    onPanResponderTerminate: () => Animated.spring(drop, { toValue: 0, useNativeDriver: true }).start(),
  }), [drop]);

  const scroll: ScrollProps = {
    onScroll: (e) => { atTop.current = e.nativeEvent.contentOffset.y <= 1; },
    scrollEventThrottle: 16,
  };
  return { handlers: pan.panHandlers, style: { transform: [{ translateY: drop }] }, scroll };
}

// For sheets whose list lives in a child component: the sheet provides its scroll props, the list reads them.
const SheetScroll = createContext<ScrollProps | null>(null);
export const SheetScrollProvider = SheetScroll.Provider;
export function useSheetScroll(): Partial<ScrollProps> {
  return useContext(SheetScroll) ?? {};
}
