# Website images: shot list

Save each file in this folder (`site/assets/img/`) with the **exact filename** below, then run
`python scripts/build_site.py --draft`. Any of `.jpg`, `.png` or `.webp` works (for example, `hero.png` is
picked up for `hero.jpg`). Until a file exists, the site shows a placeholder and the build lists
it as a launch blocker.

> **Launch rule:** AI images are fine for previews. The real launch needs **real photos of Rajni's own food**
> (launch check `real_food_photos_no_ai_images_at_launch`). Use the prompts below as a shot guide for a phone or photographer too.

**Export tips:** JPG at quality ~80, sRGB. Keep the hero under ~600 KB and the others under ~300 KB so the site loads fast on phones.

## Summary

| # | Filename | Size (aspect) | Where it appears |
|---|----------|---------------|------------------|
| 1 | `logo.png` | 512×512 (1:1), transparent | Header on every page, browser tab icon, Google listing data |
| 2 | `hero.jpg` | 2400×1500 (16:10), min 1600×1000 | Home page, full-width top banner behind the name and buttons |
| 3 | `dish-chicken-biryani.jpg` | 1200×900 (4:3) | Home, "House favorites" card: Rajni Special Chicken Biryani |
| 4 | `dish-masala-dosa.jpg` | 1200×900 (4:3) | Home, "House favorites" card: Masala Dosa |
| 5 | `dish-chicken-chettinadu.jpg` | 1200×900 (4:3) | Home, "House favorites" card: Chicken Chettinadu |
| 6 | `dish-paneer-tikka.jpg` | 1200×900 (4:3) | Home, "House favorites" card: Paneer Tikka Kebab |
| 7 | `specials.jpg` | 1200×900 (4:3) | Home, "Weekend Specials & Events" section |
| 8 | `about.jpg` | 1200×900 (4:3) | Home "Our story" section + About page |
| 9 | `catering.jpg` | 1200×900 (4:3) | Home "Feeding a crowd?" section + Catering page |

All 4:3 images are shown with rounded corners and may be trimmed slightly at the edges, so keep the food centered with a little breathing room.

**Shared style for every food prompt** (append to each prompt below):
> Professional restaurant food photography, warm golden-hour side lighting, soft shadows, shallow depth of field, rich natural colors, steam rising where hot, rustic dark wood or hammered brass surface, banana leaf and small brass bowls as props, appetizing and authentic South Indian presentation, photorealistic, no text, no logos, no watermarks, no people's faces.

---

## 1. `logo.png`
- **Use the real logo file, not AI.** Square canvas, transparent background, logo centered with ~8% padding.
- It sits on the bright red header at 40–46 px, so it must read at small sizes. If the logo is red, ask for a version with a white or cream outline/badge.
- Launch check: `real_logo_file`.

## 2. `hero.jpg`: home page banner
- **Composition is critical:** the name, tagline and buttons sit over the **left ~45%** of the photo (it gets darkened). Put the **main dish on the right**, centered around **70–75% across** and vertically centered. Phones crop the photo to a tall slice around that point, so the hero dish must sit there.
- Keep the left side calm (dark table, soft blur, a few spices), not busy.

**Prompt:**
> Wide 16:10 overhead-angled (about 45°) shot of a lavish South Indian feast on a dark wooden table. The hero dish, a large brass handi of Rajni Special Chicken Biryani with long saffron-tinted basmati grains, tender chicken pieces, fried onions, mint and a boiled egg, sits on the right side of the frame, about 70% across. Around it, slightly out of focus: a crisp golden masala dosa on a banana leaf, small brass bowls of coconut chutney, tomato chutney and sambar, a bowl of Chicken Chettinadu curry, raita with cucumber. The left 40% of the frame is darker and uncluttered: dark wood, a few scattered whole spices (star anise, cinnamon, dried red chilies, curry leaves) fading into shadow. Warm, moody, festive lighting from the right. *(+ shared style)*

## 3. `dish-chicken-biryani.jpg`: Rajni Special Chicken Biryani
> Close 45° shot of a generous serving of chicken dum biryani in a copper-and-brass handi with the lid set aside. Long-grain basmati rice with saffron and white grains, juicy bone-in chicken pieces, crispy fried onions, fresh mint and coriander, half a boiled egg. A small bowl of onion raita and a wedge of lemon beside it. Steam rising. Dish centered with space around it. *(+ shared style)*

## 4. `dish-masala-dosa.jpg`: Masala Dosa
> A long, paper-thin, golden-brown crispy masala dosa folded over spiced potato masala (yellow potatoes with mustard seeds, curry leaves and onions peeking out), served on a banana leaf on a steel plate, with three small steel bowls: coconut chutney, red tomato chutney and sambar with drumstick pieces. Shot at 30° so the lacy texture of the dosa shows. Centered. *(+ shared style)*

## 5. `dish-chicken-chettinadu.jpg`: Chicken Chettinadu
> A rustic clay or brass bowl of spicy Chicken Chettinadu curry: deep reddish-brown, thick gravy with roasted black pepper, fennel, curry leaves and bone-in chicken pieces, glistening with oil, garnished with fresh coriander. Beside it, a couple of flaky parottas and a few dried red chilies and whole black peppercorns on the table. Centered, 45° angle. *(+ shared style)*

## 6. `dish-paneer-tikka.jpg`: Paneer Tikka Kebab
> Charred tandoori paneer tikka cubes on a hot cast-iron sizzler plate: thick paneer cubes with smoky char marks and an orange yogurt-spice marinade, threaded with grilled red onion and bell pepper pieces, wisps of smoke, lemon wedges and sliced onion rings, small bowl of green mint chutney. Centered, 45° angle. *(+ shared style)*

## 7. `specials.jpg`: Weekend Specials & Events
> Overhead shot of a festive South Indian thali on a large round banana leaf over a brass plate: white rice, sambar, rasam, two vegetable poriyals, kootu, avial, papadam, pickle, curd, a small vada, and a sweet (payasam in a small brass cup and a gulab jamun). Marigold flowers and a lit brass diya (oil lamp) at the edge of the frame suggest a festival like Diwali. Warm, celebratory glow. Centered, with the diya kept small so the food dominates. *(+ shared style)*

## 8. `about.jpg`: Our story / About
- **Best as a real photo of Rajni's kitchen, dining room or the family.** AI version for previews:
> Warm, inviting interior of a small family-run Indian restaurant in the evening: wooden tables set with brass tumblers and banana-leaf placemats, soft pendant lights, a glimpse of the open kitchen in the background with a chef's hands (no face) pouring dosa batter onto a large tawa, steam and warm light. Cozy, welcoming, authentic, not luxurious. Photorealistic, warm tones, no text, no logos.

## 9. `catering.jpg`: Catering
> A catering buffet spread for an Indian celebration: a row of polished stainless-steel chafing dishes and aluminum party trays filled with chicken biryani, paneer butter masala, chana masala, vegetable pulao, a tray of medhu vada and samosas, and a tray of gulab jamun. Marigold garlands and banana leaves as table decor, warm event lighting, shallow depth of field toward the back trays. *(+ shared style)*
