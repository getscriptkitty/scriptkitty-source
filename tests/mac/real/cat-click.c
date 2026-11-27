// tests/mac/real/cat-click.c: what a person does with the mouse on the cat in the menu bar, done from a program, for
// row x5 (opening the window from the cat's menu). Built on the Mac by real-x5.sh:
//   clang -o /private/tmp/sk-catclick cat-click.c -framework ApplicationServices -framework CoreFoundation
// Run 10 and 11: System Events saw no "menu bar 2" in the cat's process, so the click was never made. This program asks the
// Accessibility API of the cat's own process (its AXExtrasMenuBar, where a status item lives) and, as a second way that
// needs no Accessibility to find the cat, reads where the cat's window is on screen (CGWindowList: the owner is the cat's
// process, the layer is the status-item layer) and posts a real mouse click there.
//
//   sk-catclick trusted                 does this program hold Accessibility (AXIsProcessTrusted)
//   sk-catclick windows PID|NAME        on-screen windows of that process id (or whose owner name holds NAME)
//   sk-catclick where PID statusitem    "X Y W H" of the cat's status item window; exit 1 when there is none
//   sk-catclick where PID menu          "X Y W H" of the menu window the cat has open (layer 100 or more); exit 1 if none
//   sk-catclick ax PID                  the cat's AXExtrasMenuBar and what is under it, with each error code
//   sk-catclick axmenu PID              AXPress on the cat's status item (the menu opens)
//   sk-catclick axpos PID TITLE         "X Y" of the centre of the menu item called TITLE (through Accessibility)
//   sk-catclick axitem PID TITLE        AXPress on that menu item
//   sk-catclick click X Y               move the mouse there and click once (a real mouse event)
//   sk-catclick key down|return|escape  press that key once
// Every call ends by itself after 30 seconds (alarm), so no step can hang a job. Measures only; it never quits the cat.
#include <ApplicationServices/ApplicationServices.h>
#include <CoreFoundation/CoreFoundation.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void cfs(CFTypeRef s, char *buf, size_t n) {
  buf[0] = 0;
  if (s && CFGetTypeID(s) == CFStringGetTypeID()) CFStringGetCString((CFStringRef)s, buf, (CFIndex)n, kCFStringEncodingUTF8);
}

static AXError last_err = kAXErrorSuccess;

static CFTypeRef attr(AXUIElementRef e, const char *name) {
  CFStringRef k = CFStringCreateWithCString(NULL, name, kCFStringEncodingUTF8);
  CFTypeRef v = NULL;
  last_err = AXUIElementCopyAttributeValue(e, k, &v);
  CFRelease(k);
  if (last_err != kAXErrorSuccess) return NULL;
  return v;
}

static int point_attr(AXUIElementRef e, CGPoint *p) {
  CFTypeRef v = attr(e, "AXPosition");
  if (!v) return 0;
  int ok = AXValueGetValue((AXValueRef)v, kAXValueCGPointType, p);
  return ok;
}

static int size_attr(AXUIElementRef e, CGSize *s) {
  CFTypeRef v = attr(e, "AXSize");
  if (!v) return 0;
  int ok = AXValueGetValue((AXValueRef)v, kAXValueCGSizeType, s);
  return ok;
}

static void describe(AXUIElementRef e, int depth) {
  char role[128], title[256], desc[256];
  CFTypeRef r = attr(e, "AXRole");  cfs(r, role, sizeof role);
  CFTypeRef t = attr(e, "AXTitle"); cfs(t, title, sizeof title);
  CFTypeRef d = attr(e, "AXDescription"); cfs(d, desc, sizeof desc);
  CGPoint p = {0, 0}; CGSize s = {0, 0};
  int hp = point_attr(e, &p);
  size_attr(e, &s);
  printf("%*sAX role=\"%s\" title=\"%s\" description=\"%s\" at=%s%.0f,%.0f size=%.0fx%.0f\n", depth * 2, "", role, title, desc,
         hp ? "" : "(none)", p.x, p.y, s.width, s.height);
  if (depth >= 4) return;
  CFTypeRef kids = attr(e, "AXChildren");
  if (!kids) { printf("%*s(AXChildren: error %d)\n", depth * 2 + 2, "", (int)last_err); return; }
  CFIndex n = CFArrayGetCount((CFArrayRef)kids);
  for (CFIndex i = 0; i < n; i++) describe((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)kids, i), depth + 1);
}

// the menu item (or any element) called TITLE under e, looked for down to depth 6
static AXUIElementRef find_title(AXUIElementRef e, const char *want, int depth) {
  char title[256];
  CFTypeRef t = attr(e, "AXTitle"); cfs(t, title, sizeof title);
  if (title[0] && strcmp(title, want) == 0) return e;
  if (depth >= 6) return NULL;
  CFTypeRef kids = attr(e, "AXChildren");
  if (!kids) return NULL;
  CFIndex n = CFArrayGetCount((CFArrayRef)kids);
  for (CFIndex i = 0; i < n; i++) {
    AXUIElementRef f = find_title((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)kids, i), want, depth + 1);
    if (f) return f;
  }
  return NULL;
}

static AXUIElementRef cat_item(pid_t pid) {
  AXUIElementRef app = AXUIElementCreateApplication(pid);
  AXUIElementSetMessagingTimeout(app, 4.0);
  CFTypeRef bar = attr(app, "AXExtrasMenuBar");
  if (!bar) { printf("no AXExtrasMenuBar in process %d (AX error %d; -25211 means Accessibility is not allowed here)\n", (int)pid, (int)last_err); return NULL; }
  CFTypeRef kids = attr((AXUIElementRef)bar, "AXChildren");
  if (!kids || CFArrayGetCount((CFArrayRef)kids) < 1) { printf("the extras menu bar of process %d has no item (AX error %d)\n", (int)pid, (int)last_err); return NULL; }
  return (AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)kids, 0);
}

static int num(CFDictionaryRef d, CFStringRef key, int *out) {
  CFTypeRef v = CFDictionaryGetValue(d, key);
  if (!v || CFGetTypeID(v) != CFNumberGetTypeID()) return 0;
  return CFNumberGetValue((CFNumberRef)v, kCFNumberIntType, out);
}

// each on-screen window: filter is a pid (digits) or part of an owner name. wantlayer: -1 any, 25 the status item
// layer, 100 the menu layers (100 or more)
static int windows(const char *filter, int wantlayer, int quiet) {
  CFArrayRef list = CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID);
  if (!list) { printf("CGWindowListCopyWindowInfo gave nothing\n"); return 1; }
  int bypid = filter[0] >= '0' && filter[0] <= '9';
  int found = 0;
  for (CFIndex i = 0; i < CFArrayGetCount(list); i++) {
    CFDictionaryRef w = (CFDictionaryRef)CFArrayGetValueAtIndex(list, i);
    int pid = -1, layer = -1;
    num(w, kCGWindowOwnerPID, &pid); num(w, kCGWindowLayer, &layer);
    char owner[128], name[256];
    cfs(CFDictionaryGetValue(w, kCGWindowOwnerName), owner, sizeof owner);
    cfs(CFDictionaryGetValue(w, kCGWindowName), name, sizeof name);
    if (bypid ? pid != atoi(filter) : strstr(owner, filter) == NULL) continue;
    if (wantlayer == 25 && layer != 25) continue;
    if (wantlayer == 100 && layer < 100) continue;
    CGRect b = CGRectZero;
    CFTypeRef bd = CFDictionaryGetValue(w, kCGWindowBounds);
    if (bd && CFGetTypeID(bd) == CFDictionaryGetTypeID()) CGRectMakeWithDictionaryRepresentation((CFDictionaryRef)bd, &b);
    CFTypeRef on = CFDictionaryGetValue(w, kCGWindowIsOnscreen);
    int onscreen = on && CFGetTypeID(on) == CFBooleanGetTypeID() && CFBooleanGetValue((CFBooleanRef)on);
    if (quiet) { if (!onscreen || b.size.width < 1) continue; printf("%.0f %.0f %.0f %.0f\n", b.origin.x, b.origin.y, b.size.width, b.size.height); return 0; }
    printf("win pid=%d owner=\"%s\" layer=%d onscreen=%d bounds=%.0f,%.0f,%.0f,%.0f name=\"%s\"\n", pid, owner, layer, onscreen,
           b.origin.x, b.origin.y, b.size.width, b.size.height, name);
    found++;
  }
  if (quiet) return 1;
  printf("%d window(s)\n", found);
  return 0;
}

static void mouse(CGEventType type, CGPoint p) {
  CGEventRef e = CGEventCreateMouseEvent(NULL, type, p, kCGMouseButtonLeft);
  if (type != kCGEventMouseMoved) CGEventSetIntegerValueField(e, kCGMouseEventClickState, 1);
  CGEventPost(kCGHIDEventTap, e);
  CFRelease(e);
}

int main(int argc, char **argv) {
  alarm(30);
  setvbuf(stdout, NULL, _IOLBF, 0);
  if (argc < 2) { fprintf(stderr, "usage: see the top of cat-click.c\n"); return 64; }
  const char *c = argv[1];
  if (!strcmp(c, "trusted")) { int t = AXIsProcessTrusted(); printf("AXIsProcessTrusted=%d\n", t); return t ? 0 : 1; }
  if (!strcmp(c, "windows") && argc >= 3) return windows(argv[2], -1, 0);
  if (!strcmp(c, "where") && argc >= 4) return windows(argv[2], !strcmp(argv[3], "menu") ? 100 : 25, 1);
  if (!strcmp(c, "ax") && argc >= 3) {
    AXUIElementRef item = cat_item((pid_t)atoi(argv[2]));
    if (!item) return 2;
    describe(item, 0);
    return 0;
  }
  if (!strcmp(c, "axmenu") && argc >= 3) {
    AXUIElementRef item = cat_item((pid_t)atoi(argv[2]));
    if (!item) return 2;
    AXUIElementSetMessagingTimeout(item, 3.0);        // a press that opens a menu may not return until it is closed
    AXError e = AXUIElementPerformAction(item, CFSTR("AXPress"));
    printf("AXPress on the cat: AX error %d\n", (int)e);
    return 0;
  }
  if ((!strcmp(c, "axpos") || !strcmp(c, "axitem")) && argc >= 4) {
    AXUIElementRef item = cat_item((pid_t)atoi(argv[2]));
    if (!item) return 2;
    AXUIElementRef m = find_title(item, argv[3], 0);
    if (!m) { printf("no element called \"%s\" under the cat (is its menu open?)\n", argv[3]); return 3; }
    if (!strcmp(c, "axpos")) {
      CGPoint p; CGSize s;
      if (!point_attr(m, &p) || !size_attr(m, &s)) { printf("no position for \"%s\"\n", argv[3]); return 4; }
      printf("%.0f %.0f\n", p.x + s.width / 2, p.y + s.height / 2);
      return 0;
    }
    AXError e = AXUIElementPerformAction(m, CFSTR("AXPress"));
    printf("AXPress on \"%s\": AX error %d\n", argv[3], (int)e);
    return e == kAXErrorSuccess ? 0 : 5;
  }
  if (!strcmp(c, "click") && argc >= 4) {
    CGPoint p = CGPointMake(atof(argv[2]), atof(argv[3]));
    mouse(kCGEventMouseMoved, p); usleep(400000);
    mouse(kCGEventLeftMouseDown, p); usleep(120000);
    mouse(kCGEventLeftMouseUp, p);
    printf("clicked at %.0f,%.0f\n", p.x, p.y);
    return 0;
  }
  if (!strcmp(c, "key") && argc >= 3) {
    CGKeyCode k = !strcmp(argv[2], "down") ? 125 : !strcmp(argv[2], "return") ? 36 : !strcmp(argv[2], "escape") ? 53 : 255;
    if (k == 255) { fprintf(stderr, "key: down, return or escape\n"); return 64; }
    CGEventRef d = CGEventCreateKeyboardEvent(NULL, k, true), u = CGEventCreateKeyboardEvent(NULL, k, false);
    CGEventPost(kCGHIDEventTap, d); usleep(80000); CGEventPost(kCGHIDEventTap, u);
    printf("key %s pressed\n", argv[2]);
    return 0;
  }
  fprintf(stderr, "usage: see the top of cat-click.c\n");
  return 64;
}
