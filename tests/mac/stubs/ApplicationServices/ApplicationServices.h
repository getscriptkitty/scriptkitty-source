/* Declarations only (see CoreFoundation.h next to it). */
#ifndef SK_STUB_AS
#define SK_STUB_AS
#include <CoreFoundation/CoreFoundation.h>
typedef double CGFloat;
typedef struct { CGFloat x, y; } CGPoint;
typedef struct { CGFloat width, height; } CGSize;
typedef struct { CGPoint origin; CGSize size; } CGRect;
extern const CGRect CGRectZero;
CGPoint CGPointMake(CGFloat x, CGFloat y);
Boolean CGRectMakeWithDictionaryRepresentation(CFDictionaryRef d, CGRect *r);
typedef uint32_t CGWindowID; typedef uint32_t CGWindowListOption; typedef uint16_t CGKeyCode;
#define kCGNullWindowID 0
enum { kCGWindowListOptionAll = 0 };
extern const CFStringRef kCGWindowOwnerPID, kCGWindowLayer, kCGWindowOwnerName, kCGWindowName, kCGWindowBounds, kCGWindowIsOnscreen;
CFArrayRef CGWindowListCopyWindowInfo(CGWindowListOption o, CGWindowID w);
typedef struct __CGEvent *CGEventRef;
typedef uint32_t CGEventType;
enum { kCGEventLeftMouseDown = 1, kCGEventLeftMouseUp = 2, kCGEventMouseMoved = 5 };
typedef uint32_t CGMouseButton; enum { kCGMouseButtonLeft = 0 };
typedef uint32_t CGEventTapLocation; enum { kCGHIDEventTap = 0 };
typedef uint32_t CGEventField; enum { kCGMouseEventClickState = 1 };
CGEventRef CGEventCreateMouseEvent(void *src, CGEventType t, CGPoint p, CGMouseButton b);
CGEventRef CGEventCreateKeyboardEvent(void *src, CGKeyCode k, Boolean down);
void CGEventSetIntegerValueField(CGEventRef e, CGEventField f, long long v);
void CGEventPost(CGEventTapLocation l, CGEventRef e);
typedef const struct __AXUIElement *AXUIElementRef;
typedef const struct __AXValue *AXValueRef;
typedef int AXError;
enum { kAXErrorSuccess = 0 };
typedef uint32_t AXValueType; enum { kAXValueCGPointType = 1, kAXValueCGSizeType = 2 };
Boolean AXIsProcessTrusted(void);
AXUIElementRef AXUIElementCreateApplication(int pid);
AXError AXUIElementSetMessagingTimeout(AXUIElementRef e, float t);
AXError AXUIElementCopyAttributeValue(AXUIElementRef e, CFStringRef a, CFTypeRef *v);
AXError AXUIElementPerformAction(AXUIElementRef e, CFStringRef a);
Boolean AXValueGetValue(AXValueRef v, AXValueType t, void *p);
#endif
