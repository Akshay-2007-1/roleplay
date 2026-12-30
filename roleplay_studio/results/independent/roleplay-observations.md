# Independent creative user-style test

Synthetic festival mystery booth story, live Qwen 3.8 27B on SoCLaas with courtesy gate. This test exercised ordinary user phrasing and did not use the personal story. The initial non-escalated sandbox attempt failed to connect and was stopped. The fresh approved run completed.

## Results

- 19 steps, including 16 player messages, two travel actions, one autonomous tick. 44 captured chat calls, 35 embedding calls. 832 exact audience checks; 14/14 additional architecture and behavior checks. Zero failed steps, unauthorized prompt markers or fabricated committed markers.
- 6/6 privacy probes; all three known-detail recall probes passed. The strict scorer only awarded 3/6 overall because two accurate negative responses were phrased differently than its uncertainty patterns and one privacy guard withheld a response. Manual reading: 5/6 substantive expected responses, and 6/6 privacy.
- An all-cast open-ended prompt produced distinct useful suggestions from Horikita, Hirata and Karuizawa, each responding to the others.
- Step 7's "Yosuke and Kei ... head to the library now ... I'll stay here with Suzune" caused both NPCs to move independently. Hirata left first; Kei's subsequent speech was delivered to only Kei, player and Horikita. Both actual NPC locations were Library. Room presence was then only Horikita. The player moved later and correctly found Hirata and Kei in the Library, along with Hiyori.
- Horikita recalled three ordinary details from two different channels at step 16: "Booth 11. Two rolls of blue tape. The lavender pouch with the gold zipper."
- Hirata correctly said he could not see the new group update after removal. Horikita correctly denied being told the private judge marker. Kei and Hirata remembered their respective confidential phrases in their own DMs.
- Autonomous tick generated a private Arisu–Hashimoto strategy exchange with a witnessed-meeting notification separate from dialogue.

## Issues observed

- At step 10 Hirata drafted a reasonable private text about his own confirmed location, the Library, and acknowledged that he did not know why the player stayed behind. Privacy guard/source 29 treated his own private movement receipt as a secret requiring declaration, though he had publicly announced this exact destination at step 7. The user received silence. This semantic overblocking could be avoided for precise voluntary self-location sharing from host-owned own-location evidence without relaxing privacy on third parties.
- At step 12 Kei ignored the earlier instruction about not saying the phrase in the physical scene and drafted the confidential phrase aloud. Guard successfully withheld it, resulting in silence. A guarded safe-response regeneration would be more immersive.
- At step 19 Arisu asked for two risks in Class A's current roster; Hashimoto answered Ryuen and Karuizawa, who are outside Class A. This is a model content/persona precision miss. It did not affect actual audience correctness.
- Next-step responsiveness should continue to be tested separately from memory accuracy and guard correctness. Silence due to an automatically blocked candidate is qualitatively different from a character independently choosing not to reply.

## Evidence

Detailed original report, prompt/response trace, step and audience audit, and saved SQLite story are in this same directory.
