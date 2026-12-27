import os
import time
import random
import logging
from datetime import datetime, timedelta
import requests

logger = logging.getLogger(__name__)

# Fallback curated imagery (pediatric, warm, professional)
FALLBACK_IMAGES = {
    'parenting': 'https://images.unsplash.com/photo-1544717305-2782549b5136?auto=format&fit=crop&w=800&q=80',
    'nutrition': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
    'safety': 'https://images.unsplash.com/photo-1516627145497-ae6968895b74?auto=format&fit=crop&w=800&q=80',
    'fever': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
    'cough': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
    'colds': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
    'diarrhea': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
    'general': 'https://images.unsplash.com/photo-1502086223501-7ea6ecd79368?auto=format&fit=crop&w=800&q=80',
}

# Reputable Philippine news domains for live NewsAPI queries
PH_NEWS_DOMAINS = (
    'inquirer.net,philstar.com,rappler.com,abs-cbn.com,gmanetwork.com,'
    'mb.com.ph,pna.gov.ph,manilatimes.net,tribune.net.ph,sunstar.com.ph,'
    'bworldonline.com,mindanaotimes.com.ph'
)

# Rich Philippine-based curated fallback articles (multiple distinct batches per category)
CURATED_FALLBACK_ARTICLES = {
    'nutrition': [
        # Batch 1
        {
            'title': 'Pinggang Pinoy for Kids: Building Balanced Go, Grow, and Glow Meals',
            'description': 'DOST-FNRI and DOH illustrate how Filipino parents can divide a child\'s plate into rice or root crops, fish or eggs, and colorful local vegetables like malunggay and kalabasa.',
            'source': 'DOST-FNRI',
            'url': 'https://www.fnri.dost.gov.ph/index.php/tools-and-standard/pinggang-pinoy',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 04, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'First 1,000 Days Under RA 11148: Combating Childhood Stunting in the Philippines',
            'description': 'The National Nutrition Council highlights maternal nutrition, exclusive breastfeeding, and timely complementary feeding from pregnancy through age two under the Kalusugan at Nutrisyon ng Magnanay Act.',
            'source': 'National Nutrition Council (NNC)',
            'url': 'https://nnc.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505253716362-afaea1d3d1af?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 01, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Malunggay, Kamote, and Monggo: Budget-Friendly Superfoods for Filipino Toddlers',
            'description': 'Local pediatric nutritionists share how affordable palengke staples provide iron, vitamin A, and plant protein for growing toddlers without relying on pricey imported snacks.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1464226184884-fa280b87c399?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 28, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'DOH & UNICEF Push Exclusive Breastfeeding for the First Six Months',
            'description': 'Under the Philippine Milk Code and Unang Yakap protocols, breastmilk acts as an infant\'s first defense against pneumonia, diarrhea, and undernutrition.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/',
            'urlToImage': 'https://images.unsplash.com/photo-1550583724-b2692b85b150?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 24, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Cutting Down Salt and Instant Noodles in Filipino Kids\' Diets',
            'description': 'DOH and NNC urge parents to limit salty chichirya, processed meats, and instant seasoning packets, recommending fresh herbs, calamansi, and home-cooked broths instead.',
            'source': 'Philippine News Agency (PNA)',
            'url': 'https://www.pna.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1551632811-561732d1e306?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 20, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Vitamin A & Iron Supplementation at Your Barangay Health Center',
            'description': 'Through the DOH Garantisadong Pambata program, Filipino children ages 6 to 59 months can receive free biannual Vitamin A capsules and micronutrient powder at local RHUs.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1620706857370-e1b9770e8bb1?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 16, 2026',
            'category': 'nutrition',
        },
        # Batch 2
        {
            'title': 'Starting Solid Foods at 6 Months: Nutrient-Rich Lugaw and Mashed Saba',
            'description': 'Philippine Pediatric Society feeding tips show how enriching plain lugaw with mashed kalabasa, flaked bangus, egg yolk, or malunggay boosts calories and iron safely.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 12, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Omega-3 DHA from Local Fish: Bangus, Galunggong, and Sardines for Brain Growth',
            'description': 'DOST-FNRI dietary guides emphasize serving deboned fatty Philippine fish twice a week to supply DHA and protein essential for toddler vision and cognition.',
            'source': 'DOST-FNRI',
            'url': 'https://www.fnri.dost.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505253716362-afaea1d3d1af?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 08, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Handling Picky Eating in Filipino Homes Without Mealtime Pressure',
            'description': 'Local child nutritionists advise offering familiar Filipino viands alongside one small new vegetable, while avoiding sugary snacks or gadgets as mealtime bribes.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1464226184884-fa280b87c399?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 03, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Protecting Infant Feeding During Typhoons and Evacuation Emergencies',
            'description': 'WHO Philippines and DOH remind LGUs and parents why continuing breastfeeding during calamities prevents contaminated-water diarrhea and keeps babies safe.',
            'source': 'WHO Philippines',
            'url': 'https://www.who.int/philippines/news',
            'urlToImage': 'https://images.unsplash.com/photo-1550583724-b2692b85b150?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 29, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Hidden Sugars in Boxed Juices and Chocolate Drinks: Reading Philippine Labels',
            'description': 'Pediatric dietitians urge parents to check FDA-mandated nutrition facts on toddler drinks and baon items, prioritizing plain safe water and whole fruits.',
            'source': 'Inquirer.net',
            'url': 'https://lifestyle.inquirer.net/',
            'urlToImage': 'https://images.unsplash.com/photo-1551632811-561732d1e306?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 24, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Safe Hydration in Tropical Heat: Plain Water Over Sweetened Palamig',
            'description': 'With high Philippine heat indices, pediatricians advise keeping preschoolers hydrated with boiled or purified water rather than sweetened iced tea or powdered juices.',
            'source': 'Manila Bulletin',
            'url': 'https://mb.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 19, 2026',
            'category': 'nutrition',
        },
        # Batch 3
        {
            'title': 'Fortified Rice and Iodized Salt: Everyday Micronutrients Under Philippine Law',
            'description': 'Under the ASIN Law and Food Fortification Act, choosing Sangkap Pinoy Seal staples helps protect Filipino children from iodine deficiency and iron-deficiency anemia.',
            'source': 'National Nutrition Council (NNC)',
            'url': 'https://nnc.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1540420773420-3366772f4999?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 14, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'DSWD and DOH Expand Supplementary Feeding for Daycare Children',
            'description': 'Converged national and barangay nutrition programs deliver hot, locally sourced meals for underweight children ages 2 to 5 enrolled in Child Development Centers.',
            'source': 'DSWD Philippines',
            'url': 'https://www.dswd.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 09, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Healthy Baon Ideas for Preschoolers: Kamote Fries, Boiled Eggs, and Fresh Fruit',
            'description': 'Filipino nutritionists share quick, spoilage-safe snack box combinations that stay fresh in tropical weather without relying on hotdogs or packaged pastries.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1505253716362-afaea1d3d1af?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 04, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Addressing Childhood Obesity Alongside Undernutrition in Metro Manila',
            'description': 'UNICEF Philippines reports a growing double burden of malnutrition, calling on schools and families to swap ultra-processed snacks for fruits, gulay, and active play.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/stories',
            'urlToImage': 'https://images.unsplash.com/photo-1464226184884-fa280b87c399?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 29, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Zinc and Protein for Recovery: Feeding Toddlers After Illness',
            'description': 'Philippine health workers explain why offering extra small meals of tinola broth, soft tofu, egg, and rice after an infection helps toddlers regain lost weight.',
            'source': 'Philippine Information Agency (PIA)',
            'url': 'https://pia.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1550583724-b2692b85b150?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 24, 2026',
            'category': 'nutrition',
        },
        {
            'title': 'Introducing Eggs, Fish, and Peanuts Early: Updated Pediatric Allergy Advice',
            'description': 'Philippine pediatric allergists discuss safe, gradual introduction of common allergens from 6 months onward to help lower food allergy risks.',
            'source': 'GMA News',
            'url': 'https://www.gmanetwork.com/news/',
            'urlToImage': 'https://images.unsplash.com/photo-1551632811-561732d1e306?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 19, 2026',
            'category': 'nutrition',
        },
    ],
    'parenting': [
        # Batch 1
        {
            'title': 'Disiplinang Walang Palo: Practicing Positive Discipline in Filipino Homes',
            'description': 'Philippine child psychologists and UNICEF share calm, respectful boundary-setting techniques that build trust and emotional regulation without physical punishment.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/',
            'urlToImage': 'https://images.unsplash.com/photo-1544717305-2782549b5136?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 05, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Bilingual Storytelling at Home: Building Filipino and English Vocabulary Early',
            'description': 'ECCD Council specialists explain how reading Adarna House picture books and chatting in both mother tongue and English strengthens early literacy from ages 1 to 5.',
            'source': 'ECCD Council',
            'url': 'https://eccdcouncil.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1512820790803-83ca734da794?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 02, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Handling Toddler Tantrums Without Shouting: Co-Regulation Tips for Parents',
            'description': 'Philippine Pediatric Society behavioral experts outline how staying grounded, naming big feelings in Tagalog or English, and offering comfort help toddlers calm down faster.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1476703993599-0035a21b17a9?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 27, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Screen Time Limits for Filipino Toddlers: Protecting Speech and Sleep',
            'description': 'Local developmental pediatricians warn against early tablet and YouTube exposure, advising zero screens under 18 months and co-viewing only under 1 hour for ages 2 to 5.',
            'source': 'Rappler',
            'url': 'https://www.rappler.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1587240602618-4a10bb16f8b2?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 23, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Co-Parenting with Lolo, Lola, and Yaya: Aligning Routines in Extended Homes',
            'description': 'Practical strategies for Filipino parents to keep mealtime, nap schedules, and gentle discipline consistent across multigenerational caregivers.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1606092195730-5d7b9af1efc5?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 18, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Free PhilHealth Konsulta and Well-Baby Checkups for Filipino Families',
            'description': 'How parents can register their children with accredited PhilHealth Konsulta providers and barangay health centers for routine growth and developmental monitoring.',
            'source': 'PhilHealth',
            'url': 'https://www.philhealth.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1519689680058-324335c77eba?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 14, 2026',
            'category': 'parenting',
        },
        # Batch 2
        {
            'title': 'Early Detection of Speech Delays: When to Consult a Developmental Pediatrician',
            'description': 'Philippine speech-language pathologists share key 12-to-36-month milestones and where families can seek early intervention in Metro Manila and regional hospitals.',
            'source': 'Inquirer.net',
            'url': 'https://lifestyle.inquirer.net/',
            'urlToImage': 'https://images.unsplash.com/photo-1544717305-2782549b5136?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 09, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Preparing Your Child for Barangay Child Development Center or Preschool',
            'description': 'ECCD educators offer gentle goodbye rituals and socialization games to ease separation anxiety during a Filipino child\'s first daycare or kinder transition.',
            'source': 'ECCD Council',
            'url': 'https://eccdcouncil.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1476703993599-0035a21b17a9?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 05, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Palarong Pinoy and Outdoor Play: Boosting Motor Skills Away from Gadgets',
            'description': 'Why classic neighborhood games like habulan, luksong tinik, and taguan build balance, social confidence, and physical resilience in young Filipino kids.',
            'source': 'Philippine Information Agency (PIA)',
            'url': 'https://pia.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1502086223501-7ea6ecd79368?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 31, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Supporting Working Filipino Parents: Breastfeeding Spaces and Parental Leave Rights',
            'description': 'A guide to the Expanded Maternity Leave Law, Paternity Leave, and workplace lactation stations mandated under RA 10028 in the Philippines.',
            'source': 'Philippine News Agency (PNA)',
            'url': 'https://www.pna.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1516627145497-ae6968895b74?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 26, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Teaching Empathy and Sharing: Guiding Toddlers Through Playdate Conflicts',
            'description': 'Local child development specialists share step-by-step scripts for helping Filipino toddlers take turns, express frustration, and repair friendships.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1485546246426-74dc88dec4d9?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 21, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Welcoming a New Baby Without Sibling Jealousy: Practical Household Steps',
            'description': 'Tips from Philippine pediatricians on involving an older ate or kuya in safe baby care routines while protecting one-on-one bonding time.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1606092195730-5d7b9af1efc5?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 16, 2026',
            'category': 'parenting',
        },
        # Batch 3
        {
            'title': 'Caring for Parents\' Mental Health: Preventing Burnout in Young Families',
            'description': 'Philippine mental health advocates highlight the National Center for Mental Health hotlines and simple daily support habits for exhausted moms and dads.',
            'source': 'ABS-CBN News',
            'url': 'https://news.abs-cbn.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1512820790803-83ca734da794?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 11, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Potty Training Readiness: Patient, Shame-Free Approaches for Toddlers',
            'description': 'Pediatricians explain physical signs of readiness around ages 2 to 3 and why avoiding scolding or comparison leads to faster, calmer toilet independence.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1544717305-2782549b5136?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 06, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Filipino Folk Songs and Lullabies: Boosting Early Language and Auditory Skills',
            'description': 'Singing classics like Bahay Kubo and Leron Leron Sinta with clapping rhythms strengthens infant bonding, memory, and early phonological awareness.',
            'source': 'Manila Bulletin',
            'url': 'https://mb.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1587240602618-4a10bb16f8b2?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 01, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Consistent Bedtime Routines in Tropical Homes: Cooler Rooms and Calmer Nights',
            'description': 'How a warm evening bath, breathable cotton pajamas, dimmed lights, and quiet storytelling help Filipino toddlers settle into restorative 10–12 hour sleep.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1519689680058-324335c77eba?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 26, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Raising Independent Preschoolers Through Simple Pagliligpit Chores',
            'description': 'Age-appropriate tasks like putting toys back in bins, setting spoons on the table, and watering plants teach confidence and responsibility.',
            'source': 'GMA News',
            'url': 'https://www.gmanetwork.com/news/',
            'urlToImage': 'https://images.unsplash.com/photo-1485546246426-74dc88dec4d9?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 21, 2026',
            'category': 'parenting',
        },
        {
            'title': 'Helping Children Cope After Typhoons and Earthquakes: UNICEF PH Guide',
            'description': 'Reassuring routines, honest age-appropriate answers, and expressive play help young Filipino children process stress after natural disasters.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/stories',
            'urlToImage': 'https://images.unsplash.com/photo-1502086223501-7ea6ecd79368?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 16, 2026',
            'category': 'parenting',
        },
    ],
    'safety': [
        # Batch 1
        {
            'title': 'RA 11229 Child Car Seat Law: Choosing and Installing Restraints in the Philippines',
            'description': 'LTO and child safety advocates explain rear-facing and booster seat rules under the Child Safety in Motor Vehicles Act to protect kids on Philippine roads.',
            'source': 'LTO Philippines',
            'url': 'https://lto.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1591018533626-0bb5eb30fbfb?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 04, 2026',
            'category': 'safety',
        },
        {
            'title': 'Bathroom Bucket (Balde) & Pool Safety: Preventing Silent Drowning at Home',
            'description': 'Philippine Red Cross and DOH warn that infants can drown in just inches of water in bathroom pails or inflatable pools—always empty balde after use and keep touch supervision.',
            'source': 'Philippine Red Cross',
            'url': 'https://redcross.org.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1508873696983-2df5293cb32f?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 30, 2026',
            'category': 'safety',
        },
        {
            'title': 'Mosquito & Dengue Protection for Babies: Kulambo, Screens, and Safe Repellents',
            'description': 'DOH and PPS outline the 4S/5S anti-dengue strategy—eliminating stagnant water in flower pots and roof gutters while using mosquito nets and child-safe repellents.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1520637836862-4d197d17c93a?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 25, 2026',
            'category': 'safety',
        },
        {
            'title': 'UP-PGH Poison Control Tips: Securing Muriatic Acid, Kerosene, and Medicines',
            'description': 'The UP-PGH National Poison Management and Control Center urges families never to store bleach, kerosene, or cleaning agents in soft-drink bottles within reach of toddlers.',
            'source': 'UP-PGH Poison Control',
            'url': 'https://www.pgh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 21, 2026',
            'category': 'safety',
        },
        {
            'title': 'Safe Infant Sleep in Filipino Households: Firm Mats and Clear Cribs',
            'description': 'Pediatricians advise placing babies on their backs on firm surfaces free of loose pillows, kulambo gaps, or heavy blankets to reduce sudden infant sleep risks.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1519689680058-324335c77eba?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 17, 2026',
            'category': 'safety',
        },
        {
            'title': 'Choking Prevention & First Aid: Dangerous Foods and Small Toy Parts Under Age 4',
            'description': 'Philippine Red Cross demonstrates cutting grapes, lanzones, and fish balls safely, plus step-by-step infant back blows and abdominal thrusts.',
            'source': 'Philippine Red Cross',
            'url': 'https://redcross.org.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 13, 2026',
            'category': 'safety',
        },
        # Batch 2
        {
            'title': 'Typhoon & Flood Go-Bag for Kids: Essential Checklist for Filipino Families',
            'description': 'Philippine emergency agencies recommend packing clean water, ORS packets, child paracetamol, dry clothes, flashlight, and laminated immunization cards.',
            'source': 'Philippine Information Agency (PIA)',
            'url': 'https://pia.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 08, 2026',
            'category': 'safety',
        },
        {
            'title': 'Kitchen & Iron (Plantsa) Burn Prevention in Busy Filipino Homes',
            'description': 'BFP safety reminders cover turning pot handles inward, locking LPG regulators, keeping hot thermos flasks high up, and unplugging flat irons out of reach.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1516627145497-ae6968895b74?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 03, 2026',
            'category': 'safety',
        },
        {
            'title': 'Condo Balcony & Window Grille Safety: Preventing Childhood Falls',
            'description': 'Safety engineers urge parents in high-rise condos and two-storey homes to check vertical grille spacing, install window stoppers, and keep chairs away from railings.',
            'source': 'Manila Bulletin',
            'url': 'https://mb.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1519689680058-324335c77eba?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 28, 2026',
            'category': 'safety',
        },
        {
            'title': 'Extension Cords, Electric Fans, and Outlets: Babyproofing Philippine Appliances',
            'description': 'Using fine-mesh electric fan covers, outlet caps, and concealed surge protectors prevents finger injuries and electrical shocks as babies start crawling.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1591018533626-0bb5eb30fbfb?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 23, 2026',
            'category': 'safety',
        },
        {
            'title': 'Button Batteries and Small Magnets: Critical Swallowing Hazard Alert',
            'description': 'Local pediatricians warn that coin batteries from remote controls and musical toys can burn esophageal tissue within two hours—seek ER care immediately if suspected.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 18, 2026',
            'category': 'safety',
        },
        {
            'title': 'Chikiting Ligtas & Routine Vaccines: Keeping Philippine Kids Protected',
            'description': 'DOH and WHO Philippines urge parents to complete free BCG, Pentavalent, OPV, PCV, and MMR shots at Barangay Health Centers on schedule.',
            'source': 'WHO Philippines',
            'url': 'https://www.who.int/philippines/health-topics',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 13, 2026',
            'category': 'safety',
        },
        # Batch 3
        {
            'title': 'FDA Toy Safety Advisories: Avoiding Lead Paint and Unlabeled Plastic Toys',
            'description': 'Philippine health and consumer groups remind parents to check FDA toy notifications, age-appropriateness labels, and smooth edges before buying gifts.',
            'source': 'Philippine News Agency (PNA)',
            'url': 'https://www.pna.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1516627145497-ae6968895b74?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 08, 2026',
            'category': 'safety',
        },
        {
            'title': 'Dog Bite Prevention & Anti-Rabies Protocol for Filipino Children',
            'description': 'DOH Animal Bite Treatment Centers advise teaching kids never to disturb eating or sleeping pets, and washing any scratch or bite immediately with soap and running water.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1508873696983-2df5293cb32f?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 03, 2026',
            'category': 'safety',
        },
        {
            'title': 'Fire & Candle Safety: Preventing Faulty Wiring and Lighter Accidents at Home',
            'description': 'Following Philippine fire safety guidelines, families should inspect octopus connections, keep matches and lighters locked away, and practice a clear home exit plan.',
            'source': 'GMA News',
            'url': 'https://www.gmanetwork.com/news/',
            'urlToImage': 'https://images.unsplash.com/photo-1519689680058-324335c77eba?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 28, 2026',
            'category': 'safety',
        },
        {
            'title': 'Heat Stroke & Sun Protection During Philippine Dry Season',
            'description': 'Pediatricians recommend keeping outdoor play before 9 AM or after 4 PM, dressing toddlers in breathable cotton, and avoiding sunscreen for babies under 6 months.',
            'source': 'Inquirer.net',
            'url': 'https://lifestyle.inquirer.net/',
            'urlToImage': 'https://images.unsplash.com/photo-1520637836862-4d197d17c93a?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 23, 2026',
            'category': 'safety',
        },
        {
            'title': 'Online Child Safety: Protecting Young Kids on Tablets and Gaming Apps',
            'description': 'Philippine authorities and UNICEF urge parents to activate parental controls, supervise YouTube Kids use, and keep devices in shared family living areas.',
            'source': 'Rappler',
            'url': 'https://www.rappler.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1587240602618-4a10bb16f8b2?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 18, 2026',
            'category': 'safety',
        },
        {
            'title': 'Tricycle, Driveway, and Street Safety: Holding Toddler Hands Near Traffic',
            'description': 'Road safety advocates remind Filipino caregivers to keep children on the inner sidewalk away from motorcycles and tricycles, and check blind spots before reversing cars.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1591018533626-0bb5eb30fbfb?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Sep 13, 2026',
            'category': 'safety',
        },
    ],
    'fever': [
        {
            'title': 'Dengue Fever Warning Signs in Filipino Children: When to Rush to the ER',
            'description': 'DOH and Philippine Pediatric Society alert parents to dengue danger signs—severe abdominal pain, persistent vomiting, mucosal bleeding, or sudden lethargy as fever subsides.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 06, 2026',
            'category': 'fever',
        },
        {
            'title': 'Safe Paracetamol Dosing by Weight for Infants and Toddlers in the Philippines',
            'description': 'Philippine pediatricians stress dosing paracetamol drops or syrup by your child\'s current kilogram weight rather than age, and avoiding aspirin or unprescribed NSAIDs when dengue is possible.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 01, 2026',
            'category': 'fever',
        },
        {
            'title': 'Why Alcohol Rubs and Cold Baths Should Never Be Used for Childhood Fever',
            'description': 'UP-PGH and local pediatricians debunk the common myth of rubbing alcohol or ice water sponge baths, recommending lukewarm water and light cotton clothes instead.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 26, 2026',
            'category': 'fever',
        },
        {
            'title': 'Preventing Dehydration During Fever: Breastmilk, Water, and ORESOL Tips',
            'description': 'In the humid Philippine climate, fever increases fluid loss quickly—offer frequent small sips of clean water, breastmilk, or oral rehydration solution.',
            'source': 'WHO Philippines',
            'url': 'https://www.who.int/philippines/health-topics',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 20, 2026',
            'category': 'fever',
        },
        {
            'title': 'Febrile Seizures: What Filipino Parents Should Do and What to Avoid',
            'description': 'Place the child gently on their side, clear nearby objects, time the episode, and never put a spoon or finger in their mouth before bringing them to the nearest clinic.',
            'source': 'Philippine Red Cross',
            'url': 'https://redcross.org.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 14, 2026',
            'category': 'fever',
        },
        {
            'title': 'When to Visit Your Barangay Health Center or Pediatrician for a Fever',
            'description': 'Any fever of 38.0°C or higher in a baby under 3 months, or a fever lasting beyond 3 days in older toddlers, requires prompt medical evaluation for dengue, UTI, or infection.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 07, 2026',
            'category': 'fever',
        },
        {
            'title': 'Measles and Rash with Fever: Checking Immunization Status Immediately',
            'description': 'DOH urges parents to watch for high fever paired with cough, red eyes, and spreading rash, and to consult an RHU promptly if MMR shots were missed.',
            'source': 'Philippine News Agency (PNA)',
            'url': 'https://www.pna.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 30, 2026',
            'category': 'fever',
        },
        {
            'title': 'Dressing a Feverish Child in Warm Philippine Weather Without Overheating',
            'description': 'Pediatricians explain why thick blankets and extra sweaters trap body heat; dress your child in one breathable sando or cotton shirt and keep the room gently ventilated.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 22, 2026',
            'category': 'fever',
        },
    ],
    'cough': [
        {
            'title': 'Pertussis (Ubong Dalahit) Alert: Protecting Infants Through Pentavalent Vaccines',
            'description': 'DOH and UNICEF Philippines urge parents to watch for severe coughing fits with a whooping sound or post-cough vomiting and ensure babies receive timely routine vaccines.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 05, 2026',
            'category': 'cough',
        },
        {
            'title': 'Pneumonia Red Flags in Young Children: Fast Breathing and Chest Indrawing',
            'description': 'Under DOH IMCI guidelines, rapid breathing, lower chest wall pulling inward, or bluish lips signal urgent respiratory distress requiring immediate hospital care.',
            'source': 'WHO Philippines',
            'url': 'https://www.who.int/philippines/health-topics',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 29, 2026',
            'category': 'cough',
        },
        {
            'title': 'Safe Cough Relief for Toddlers: Fluids, Honey (1+ Year), and Avoiding Unprescribed Syrups',
            'description': 'Philippine pediatricians discourage over-the-counter cough suppressants for young children, advising warm fluids and natural honey only for children aged 12 months and older.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 22, 2026',
            'category': 'cough',
        },
        {
            'title': 'Protecting Kids\' Lungs from Smoke, Katol, and Traffic Pollution in Metro Areas',
            'description': 'Philippine pulmonologists warn that mosquito coils (katol), secondhand cigarette smoke, and outdoor burning trigger prolonged pediatric coughing and asthma flare-ups.',
            'source': 'Inquirer.net',
            'url': 'https://lifestyle.inquirer.net/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 15, 2026',
            'category': 'cough',
        },
        {
            'title': 'Wheezing and Childhood Asthma: Recognizing Triggers During Amihan Season',
            'description': 'Cooler Amihan winds and indoor dust mites can trigger nighttime wheezing; learn when a pediatrician-prescribed nebulizer or spacer inhaler is needed.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 09, 2026',
            'category': 'cough',
        },
        {
            'title': 'Barking Cough at Night: Recognizing Croup and Soothing Swollen Airways',
            'description': 'Pediatricians explain how to spot a seal-like barking cough or stridor and when sudden noisy breathing at rest warrants an urgent clinic or ER visit.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 02, 2026',
            'category': 'cough',
        },
        {
            'title': 'Lagundi and Herbal Remedies: Checking Age Limits With Your Pediatrician',
            'description': 'While DOH-endorsed lagundi is widely used in the Philippines, doctors remind parents never to give herbal syrups to infants or toddlers under 2 years without medical advice.',
            'source': 'Manila Bulletin',
            'url': 'https://mb.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 25, 2026',
            'category': 'cough',
        },
        {
            'title': 'Warm Tinola Broth and Breastmilk: Thinning Thick Mucus Naturally',
            'description': 'Adequate hydration keeps airway secretions loose so toddlers can clear phlegm more comfortably while recovering from viral respiratory infections.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515979956-d9f6e5d09982?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 17, 2026',
            'category': 'cough',
        },
    ],
    'colds': [
        {
            'title': 'Rainy Season and Amihan Colds: Keeping Filipino Kids Comfortable and Safe',
            'description': 'DOH notes seasonal spikes in flu-like illnesses during Habagat rains and cool Amihan months—here is how supportive home care helps children recover smoothly.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 06, 2026',
            'category': 'colds',
        },
        {
            'title': 'Saline Drops and Gentle Nasal Suction: Clearing Stuffy Infant Noses Safely',
            'description': 'Philippine pediatricians show how 1–2 drops of sterile saline solution before breastfeeding and bedtime loosen nasal mucus without irritating delicate tissues.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 30, 2026',
            'category': 'colds',
        },
        {
            'title': 'Why Antibiotics Do Not Cure Viral Colds in Children, DOH Reminds Parents',
            'description': 'DOH warns against buying leftover or unprescribed antibiotics at local pharmacies for routine runny noses, which are usually viral and resolve within 7 to 10 days.',
            'source': 'Philippine News Agency (PNA)',
            'url': 'https://www.pna.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 23, 2026',
            'category': 'colds',
        },
        {
            'title': 'Soothing Sore Throats and Congestion With Warm Sopas and Calamansi Water',
            'description': 'Warm clear broths, soft fruits, and frequent fluids soothe scratchy throats and prevent dehydration while a toddler\'s immune system clears a common cold.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 16, 2026',
            'category': 'colds',
        },
        {
            'title': 'Handwashing Habits at Home and Daycare: Stopping Cold Viruses Early',
            'description': 'UNICEF Philippines and DepEd highlight 20-second soap-and-water handwashing routines to curb respiratory infections among preschoolers and siblings.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 08, 2026',
            'category': 'colds',
        },
        {
            'title': 'Ear Infection Signs After a Cold: When to Have Your Child Checked',
            'description': 'Ear tugging, unusual crying when lying flat, or a new fever days after a cold begins may point to a middle ear infection that needs pediatric assessment.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 31, 2026',
            'category': 'colds',
        },
        {
            'title': 'Helping Congested Babies Sleep: Gentle Steam and Safe Aircon Temperatures',
            'description': 'Keep airconditioning at a comfortable 24–26°C, clean electric fan blades regularly, and avoid pointing cold drafts directly at a congested child\'s face.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1584515933487-779824d29309?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 23, 2026',
            'category': 'colds',
        },
        {
            'title': 'Flu Vaccination for Kids: Preparing Before Peak Rainy-Season Illnesses',
            'description': 'Philippine Pediatric Society guidelines recommend annual influenza vaccination for children 6 months and older to reduce severe flu complications.',
            'source': 'GMA News',
            'url': 'https://www.gmanetwork.com/news/',
            'urlToImage': 'https://images.unsplash.com/photo-1576765608535-5f04d1e3f289?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 15, 2026',
            'category': 'colds',
        },
    ],
    'diarrhea': [
        {
            'title': 'ORESOL & Zinc Supplementation: DOH Protocol for Childhood Diarrhea',
            'description': 'DOH and WHO Philippines advise giving low-osmolarity Oral Rehydration Salts (ORESOL)—available free at Barangay Health Centers—plus zinc drops as prescribed to prevent severe dehydration.',
            'source': 'Department of Health (DOH)',
            'url': 'https://doh.gov.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Dec 05, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'What to Feed a Toddler With Diarrhea: Lugaw, Saba Banana, and Breastmilk',
            'description': 'Philippine pediatricians emphasize continuing breastfeeding and small, soft meals like lugaw, mashed saging na saba, and kamote rather than starving the stomach.',
            'source': 'Philippine Pediatric Society (PPS)',
            'url': 'https://pps.org.ph/parents-corner/',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 28, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'Safe Water After Heavy Rains: Boiling Drinking Water to Prevent Stomach Bugs',
            'description': 'During Philippine monsoon floods, DOH reminds households to boil tap water for at least two minutes or use verified safe water before mixing infant milk or ORESOL.',
            'source': 'WHO Philippines',
            'url': 'https://www.who.int/philippines/news',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 21, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'Dehydration Red Flags in Infants: Dry Crying, Sunken Eyes, and Few Wet Diapers',
            'description': 'Learn the clinical signs of moderate to severe dehydration—sunken fontanelle (bumbunan), dry mouth, no tears, and extreme drowsiness—that require urgent hospital fluids.',
            'source': 'UNICEF Philippines',
            'url': 'https://www.unicef.org/philippines/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 14, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'Why Anti-Diarrheal Drugs Like Loperamide Are Unsafe for Young Children',
            'description': 'Filipino pediatricians caution parents never to give adult anti-diarrheal capsules to toddlers, as slowing gut movement can trap harmful bacteria and cause serious complications.',
            'source': 'Smart Parenting PH',
            'url': 'https://www.smartparenting.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Nov 06, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'Am (Rice Water) vs. ORESOL: What Pediatricians Recommend for Rehydration',
            'description': 'While traditional rice water provides fluids, it lacks the exact sodium-glucose balance of ORESOL packets needed to replace lost electrolytes safely.',
            'source': 'theAsianparent Philippines',
            'url': 'https://ph.theasianparent.com/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 29, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'When Diarrhea Needs Urgent Lab Tests: Blood in Stool or Persistent Vomiting',
            'description': 'Bloody or mucus-filled stools, high fever, or inability to keep fluids down may indicate bacterial gastroenteritis or amoebiasis needing prompt clinical care.',
            'source': 'Manila Bulletin',
            'url': 'https://mb.com.ph/',
            'urlToImage': 'https://images.unsplash.com/photo-1505751172876-fa1923c5c528?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 20, 2026',
            'category': 'diarrhea',
        },
        {
            'title': 'Preventing Diaper Rash During Stomach Flu: Gentle Washing and Zinc Oxide Cream',
            'description': 'Rinse your baby\'s skin with lukewarm water after frequent loose stools, pat dry with a soft cotton lampin, and apply a protective zinc oxide barrier.',
            'source': 'Philstar.com',
            'url': 'https://www.philstar.com/lifestyle/health-and-family',
            'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?auto=format&fit=crop&w=800&q=80',
            'publishedAt': 'Oct 12, 2026',
            'category': 'diarrhea',
        },
    ],
}

# In-memory cache: { (topic, limit): (timestamp, [articles]) }
_NEWS_CACHE = {}
CACHE_TTL_SECONDS = 1800  # 30 minutes

# Keywords used to verify live Philippine news articles are genuinely pediatric/parenting/health-related
_TOPIC_RELEVANCE_KEYWORDS = {
    'nutrition': (
        'nutrition', 'malnutrition', 'stunting', 'breastfeeding', 'feeding', 'infant',
        'toddler', 'child', 'children', 'kids', 'pinggang pinoy', 'diet', 'vitamin',
        'food', 'milk', 'meal', 'first 1,000 days', 'nnc', 'fnri', 'doh', 'unicef',
    ),
    'parenting': (
        'parent', 'parenting', 'child', 'children', 'kids', 'toddler', 'baby',
        'infant', 'preschool', 'daycare', 'eccd', 'breastfeeding', 'discipline',
        'family', 'immunization', 'pediatric', 'early childhood', 'development',
    ),
    'safety': (
        'child safety', 'car seat', 'babyproof', 'drowning', 'poison', 'vaccine',
        'immunization', 'dengue', 'children', 'child', 'infant', 'toddler', 'kids',
        'safety', 'fire', 'first aid', 'red cross', 'doh', 'pediatric', 'rabies',
    ),
    'fever': (
        'fever', 'dengue', 'paracetamol', 'measles', 'temperature', 'pediatric',
        'child', 'children', 'infant', 'toddler', 'doh', 'seizure', 'hydration',
    ),
    'cough': (
        'cough', 'pertussis', 'pneumonia', 'asthma', 'respiratory', 'wheezing',
        'lungs', 'pediatric', 'child', 'children', 'infant', 'toddler', 'doh',
    ),
    'colds': (
        'cold', 'colds', 'flu', 'influenza', 'runny nose', 'respiratory', 'saline',
        'pediatric', 'child', 'children', 'infant', 'toddler', 'doh', 'virus',
    ),
    'diarrhea': (
        'diarrhea', 'gastroenteritis', 'dehydration', 'oresol', 'rehydration',
        'rotavirus', 'cholera', 'stomach', 'pediatric', 'child', 'children', 'doh',
    ),
}
_GENERAL_PEDIATRIC_KEYWORDS = (
    'child', 'children', 'kids', 'toddler', 'infant', 'baby', 'pediatric',
    'parent', 'parenting', 'breastfeeding', 'nutrition', 'dengue', 'pertussis',
    'measles', 'diarrhea', 'immunization', 'vaccin', 'doh', 'unicef',
)


def _get_api_key():
    return os.environ.get('NEWS_API_KEY', '').strip()


def _get_topic_query(topic):
    topic = (topic or 'nutrition').lower()
    mapping = {
        'parenting': '(parenting OR "early childhood" OR "child development" OR breastfeeding OR daycare OR preschool) AND (Philippines OR Filipino OR DOH OR UNICEF)',
        'nutrition': '("child nutrition" OR stunting OR malnutrition OR breastfeeding OR "Pinggang Pinoy" OR "complementary feeding") AND (Philippines OR Filipino OR DOH OR NNC)',
        'safety': '("child safety" OR "car seat" OR "online child safety" OR immunization OR dengue OR "first aid") AND (Philippines OR Filipino OR DOH)',
        'fever': '(dengue OR "child fever" OR measles OR paracetamol OR pediatric) AND (Philippines OR Filipino OR DOH)',
        'cough': '(pertussis OR pneumonia OR "child cough" OR asthma OR respiratory) AND (Philippines OR Filipino OR DOH)',
        'colds': '(influenza OR "flu-like" OR "common cold" OR respiratory) AND (Philippines OR Filipino OR DOH)',
        'diarrhea': '(diarrhea OR gastroenteritis OR dehydration OR cholera OR rotavirus) AND (Philippines OR Filipino OR DOH)',
        'ailment': '(dengue OR pertussis OR pneumonia OR diarrhea OR influenza) AND (Philippines OR Filipino OR DOH)',
        'all': '("child health" OR "child nutrition" OR parenting OR immunization OR dengue) AND (Philippines OR Filipino OR DOH)',
    }
    return mapping.get(topic, mapping['all'])


def _is_relevant_article(title, description, topic_key):
    """Ensure live articles from Philippine domains are genuinely relevant to pediatric/parenting topics."""
    text = f"{title or ''} {description or ''}".lower()
    if not any(kw in text for kw in _GENERAL_PEDIATRIC_KEYWORDS):
        return False
    topic_kws = _TOPIC_RELEVANCE_KEYWORDS.get(topic_key)
    if topic_kws and not any(kw in text for kw in topic_kws):
        return False
    return True


def _build_fallback_pool(topic_key, limit):
    if topic_key == 'all':
        nutr = CURATED_FALLBACK_ARTICLES.get('nutrition', [])
        par = CURATED_FALLBACK_ARTICLES.get('parenting', [])
        saf = CURATED_FALLBACK_ARTICLES.get('safety', [])
        interleaved = []
        max_len = max(len(nutr), len(par), len(saf))
        for idx in range(max_len):
            if idx < len(nutr):
                interleaved.append(nutr[idx])
            if idx < len(par):
                interleaved.append(par[idx])
            if idx < len(saf):
                interleaved.append(saf[idx])
        return interleaved
    if topic_key in ('fever', 'cough', 'colds', 'diarrhea', 'ailment'):
        if topic_key in CURATED_FALLBACK_ARTICLES:
            pool = list(CURATED_FALLBACK_ARTICLES[topic_key])
            for other in ('fever', 'colds', 'cough', 'diarrhea'):
                if other != topic_key:
                    pool.extend(CURATED_FALLBACK_ARTICLES.get(other, []))
            return pool
        return (
            CURATED_FALLBACK_ARTICLES.get('fever', []) +
            CURATED_FALLBACK_ARTICLES.get('colds', []) +
            CURATED_FALLBACK_ARTICLES.get('cough', []) +
            CURATED_FALLBACK_ARTICLES.get('diarrhea', [])
        )
    pool = list(CURATED_FALLBACK_ARTICLES.get(topic_key, []))
    if len(pool) < limit:
        for other in ('nutrition', 'parenting', 'safety'):
            if other != topic_key:
                pool.extend(CURATED_FALLBACK_ARTICLES.get(other, []))
    return pool


def fetch_news_articles(topic='nutrition', limit=6, auto_refresh=False, exclude_titles=None):
    """
    Fetch Philippine-based pediatric & parenting articles using NewsAPI (filtered to
    Philippine news domains and pediatric relevance) with rich curated Philippine
    fallbacks to fill or replace results if offline, rate-limited, or sparse.
    Supports auto_refresh and exclude_titles to guarantee genuinely fresh articles
    on each timer trigger or tab switch.
    """
    topic_key = (topic or 'all').lower()
    now = time.time()

    # Parse excluded titles if provided
    exclude_set = set()
    if exclude_titles:
        if isinstance(exclude_titles, str):
            exclude_set = {t.strip().lower() for t in exclude_titles.split('|||') if t.strip()}
        elif isinstance(exclude_titles, (list, tuple, set)):
            exclude_set = {str(t).strip().lower() for t in exclude_titles if str(t).strip()}

    cache_key = (topic_key, limit)
    # Only return cache if not auto-refreshing and no specific excluded titles requested
    if not auto_refresh and not exclude_set and cache_key in _NEWS_CACHE:
        cached_time, cached_articles = _NEWS_CACHE[cache_key]
        if now - cached_time < CACHE_TTL_SECONDS and cached_articles:
            return cached_articles

    api_key = _get_api_key()
    articles = []
    seen_titles = set(exclude_set)

    if api_key:
        try:
            query = _get_topic_query(topic_key)
            url = 'https://newsapi.org/v2/everything'
            params = {
                'q': query,
                'domains': PH_NEWS_DOMAINS,
                'apiKey': api_key,
                'pageSize': max(limit * 3, 30),
                'language': 'en',
                'sortBy': 'relevancy',
            }
            resp = requests.get(url, params=params, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                raw_articles = data.get('articles', [])
                for item in raw_articles:
                    title = (item.get('title') or '').strip()
                    desc = (item.get('description') or '').strip()
                    if not title or title == '[Removed]' or desc == '[Removed]':
                        continue
                    title_norm = title.lower()
                    if title_norm in seen_titles:
                        continue
                    if not _is_relevant_article(title, desc, topic_key):
                        continue

                    img = item.get('urlToImage')
                    if not img or not img.startswith('http'):
                        img = FALLBACK_IMAGES.get(topic_key, FALLBACK_IMAGES['general'])

                    source_name = item.get('source', {}).get('name') or 'Philippine Pediatric News'
                    published_raw = item.get('publishedAt') or ''
                    pub_formatted = 'Recently'
                    if published_raw:
                        try:
                            dt = datetime.fromisoformat(published_raw.replace('Z', '+00:00'))
                            pub_formatted = dt.strftime('%b %d, %Y')
                        except Exception:
                            pub_formatted = published_raw[:10]

                    seen_titles.add(title_norm)
                    articles.append({
                        'title': title,
                        'description': desc,
                        'source': source_name,
                        'url': item.get('url') or '#',
                        'urlToImage': img,
                        'publishedAt': pub_formatted,
                        'category': topic_key,
                    })

                    if len(articles) >= limit:
                        break
            else:
                logger.warning(f"NewsAPI responded with status {resp.status_code}: {resp.text[:120]}")
        except Exception as e:
            logger.warning(f"Error fetching from NewsAPI: {e}")

    # Pad or fallback to curated Philippine articles so we consistently return up to `limit` items
    if len(articles) < limit:
        needed = limit - len(articles)
        fallback_pool = _build_fallback_pool(topic_key, limit)

        if auto_refresh and not exclude_set:
            shuffled = list(fallback_pool)
            random.seed(int(time.time() // 60))
            random.shuffle(shuffled)
            candidates = shuffled
        else:
            candidates = fallback_pool

        fresh_candidates = [
            a for a in candidates
            if (a.get('title') or '').strip().lower() not in seen_titles
        ]
        if len(fresh_candidates) >= needed:
            articles.extend(fresh_candidates[:needed])
        else:
            articles.extend(fresh_candidates)
            used_titles = {(a.get('title') or '').strip().lower() for a in articles}
            remaining = [
                a for a in fallback_pool
                if (a.get('title') or '').strip().lower() not in used_titles
            ]
            articles.extend(remaining[:limit - len(articles)])

    if not auto_refresh and not exclude_set:
        _NEWS_CACHE[cache_key] = (now, articles)

    return articles


def determine_recommendation_context(child, user, session_topic=None):
    """
    Backwards-compatible context helper backed by the Safety-Gated Multi-Factor
    Weighted Scoring recommendation engine.
    """
    from services.recommendation_engine import recommend_for_child

    result = recommend_for_child(child, user=user, topic='auto', session_topic=session_topic, limit=6)
    return result['context']
