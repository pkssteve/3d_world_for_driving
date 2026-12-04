const stages = [
  { name: "초등학생", height: 1.32, width: .32, stride: .87, bag: true },
  { name: "중학생", height: 1.51, width: .36, stride: .97, bag: true },
  { name: "고등학생", height: 1.65, width: .39, stride: 1.02, bag: true },
  { name: "대학생", height: 1.71, width: .40, stride: 1.10, bag: true },
  { name: "성인", height: 1.72, width: .44, stride: 1.03, bag: false },
  { name: "노년층", height: 1.59, width: .41, stride: .77, bag: false },
];
const distribution = [0, 1, 2, 3, 4, 4, 4, 5, 5];

export function pedestrianProfile(identity) {
  const age = distribution[Math.floor(identity / 2) % distribution.length];
  const sex = identity % 2 ? "여성" : "남성";
  const variant = Math.floor(identity / (distribution.length * 2));
  const appearance = stages[age];
  return { ...appearance, age, sex, senior: age === 5, tallHair: sex === "여성" && variant % 3 !== 0,
    height: appearance.height + (sex === "남성" ? .04 : -.04) + (variant % 4 - 1.5) * .03,
    tone: (variant + identity * 7) % 5, backpack: appearance.bag && (age <= 2 || variant % 3 !== 0),
    glasses: (age >= 4 && variant % 4 === 0) || (age < 4 && variant % 11 === 0) };
}
