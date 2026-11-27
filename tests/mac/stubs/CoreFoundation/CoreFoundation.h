/* Declarations only, copied from memory of Apple's headers, so that gcc -fsyntax-only on a Linux machine can catch a typo
   in tests/mac/real/cat-click.c (tests/mac/check-mac-x5-extra.sh). Not the real headers; nothing here runs. */
#ifndef SK_STUB_CF
#define SK_STUB_CF
#include <stdint.h>
typedef const void *CFTypeRef;
typedef const struct __CFString *CFStringRef;
typedef const struct __CFArray *CFArrayRef;
typedef const struct __CFDictionary *CFDictionaryRef;
typedef const struct __CFNumber *CFNumberRef;
typedef const struct __CFBoolean *CFBooleanRef;
typedef const struct __CFAllocator *CFAllocatorRef;
typedef long CFIndex;
typedef unsigned long CFTypeID;
typedef uint32_t CFStringEncoding;
typedef CFIndex CFNumberType;
typedef unsigned char Boolean;
#define kCFStringEncodingUTF8 ((CFStringEncoding)0x08000100)
#define kCFNumberIntType ((CFNumberType)9)
#define CFSTR(x) ((CFStringRef)(x))
#define NULL ((void *)0)
CFStringRef CFStringCreateWithCString(CFAllocatorRef a, const char *c, CFStringEncoding e);
Boolean CFStringGetCString(CFStringRef s, char *buf, CFIndex n, CFStringEncoding e);
void CFRelease(CFTypeRef c);
CFTypeID CFGetTypeID(CFTypeRef c);
CFTypeID CFStringGetTypeID(void);
CFTypeID CFNumberGetTypeID(void);
CFTypeID CFBooleanGetTypeID(void);
CFTypeID CFDictionaryGetTypeID(void);
CFIndex CFArrayGetCount(CFArrayRef a);
const void *CFArrayGetValueAtIndex(CFArrayRef a, CFIndex i);
const void *CFDictionaryGetValue(CFDictionaryRef d, const void *key);
Boolean CFNumberGetValue(CFNumberRef n, CFNumberType t, void *p);
Boolean CFBooleanGetValue(CFBooleanRef b);
#endif
