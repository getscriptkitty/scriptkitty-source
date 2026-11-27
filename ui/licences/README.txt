The window's page (ui/web/room.html) ships no font files and no pictures from anyone else.
Its letters, its cat and its room are drawn pixel by pixel in ui/room/draw.py and written out by
ui/room/export.py. Nothing in ui/web/room/ was fetched, bought or made by an image model.

The font files the old page shipped (Chakra Petch, Silkscreen, IBM Plex Mono, each under the SIL
Open Font License 1.1) left the tree together with that page. They and their licence texts are in
git history only.
