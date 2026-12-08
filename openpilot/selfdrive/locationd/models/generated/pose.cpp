#include "pose.h"

namespace {
#define DIM 18
#define EDIM 18
#define MEDIM 18
typedef void (*Hfun)(double *, double *, double *);
const static double MAHA_THRESH_4 = 7.814727903251177;
const static double MAHA_THRESH_10 = 7.814727903251177;
const static double MAHA_THRESH_13 = 7.814727903251177;
const static double MAHA_THRESH_14 = 7.814727903251177;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_8598184127918071130) {
   out_8598184127918071130[0] = delta_x[0] + nom_x[0];
   out_8598184127918071130[1] = delta_x[1] + nom_x[1];
   out_8598184127918071130[2] = delta_x[2] + nom_x[2];
   out_8598184127918071130[3] = delta_x[3] + nom_x[3];
   out_8598184127918071130[4] = delta_x[4] + nom_x[4];
   out_8598184127918071130[5] = delta_x[5] + nom_x[5];
   out_8598184127918071130[6] = delta_x[6] + nom_x[6];
   out_8598184127918071130[7] = delta_x[7] + nom_x[7];
   out_8598184127918071130[8] = delta_x[8] + nom_x[8];
   out_8598184127918071130[9] = delta_x[9] + nom_x[9];
   out_8598184127918071130[10] = delta_x[10] + nom_x[10];
   out_8598184127918071130[11] = delta_x[11] + nom_x[11];
   out_8598184127918071130[12] = delta_x[12] + nom_x[12];
   out_8598184127918071130[13] = delta_x[13] + nom_x[13];
   out_8598184127918071130[14] = delta_x[14] + nom_x[14];
   out_8598184127918071130[15] = delta_x[15] + nom_x[15];
   out_8598184127918071130[16] = delta_x[16] + nom_x[16];
   out_8598184127918071130[17] = delta_x[17] + nom_x[17];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_7080697599154727565) {
   out_7080697599154727565[0] = -nom_x[0] + true_x[0];
   out_7080697599154727565[1] = -nom_x[1] + true_x[1];
   out_7080697599154727565[2] = -nom_x[2] + true_x[2];
   out_7080697599154727565[3] = -nom_x[3] + true_x[3];
   out_7080697599154727565[4] = -nom_x[4] + true_x[4];
   out_7080697599154727565[5] = -nom_x[5] + true_x[5];
   out_7080697599154727565[6] = -nom_x[6] + true_x[6];
   out_7080697599154727565[7] = -nom_x[7] + true_x[7];
   out_7080697599154727565[8] = -nom_x[8] + true_x[8];
   out_7080697599154727565[9] = -nom_x[9] + true_x[9];
   out_7080697599154727565[10] = -nom_x[10] + true_x[10];
   out_7080697599154727565[11] = -nom_x[11] + true_x[11];
   out_7080697599154727565[12] = -nom_x[12] + true_x[12];
   out_7080697599154727565[13] = -nom_x[13] + true_x[13];
   out_7080697599154727565[14] = -nom_x[14] + true_x[14];
   out_7080697599154727565[15] = -nom_x[15] + true_x[15];
   out_7080697599154727565[16] = -nom_x[16] + true_x[16];
   out_7080697599154727565[17] = -nom_x[17] + true_x[17];
}
void H_mod_fun(double *state, double *out_166049590352328040) {
   out_166049590352328040[0] = 1.0;
   out_166049590352328040[1] = 0.0;
   out_166049590352328040[2] = 0.0;
   out_166049590352328040[3] = 0.0;
   out_166049590352328040[4] = 0.0;
   out_166049590352328040[5] = 0.0;
   out_166049590352328040[6] = 0.0;
   out_166049590352328040[7] = 0.0;
   out_166049590352328040[8] = 0.0;
   out_166049590352328040[9] = 0.0;
   out_166049590352328040[10] = 0.0;
   out_166049590352328040[11] = 0.0;
   out_166049590352328040[12] = 0.0;
   out_166049590352328040[13] = 0.0;
   out_166049590352328040[14] = 0.0;
   out_166049590352328040[15] = 0.0;
   out_166049590352328040[16] = 0.0;
   out_166049590352328040[17] = 0.0;
   out_166049590352328040[18] = 0.0;
   out_166049590352328040[19] = 1.0;
   out_166049590352328040[20] = 0.0;
   out_166049590352328040[21] = 0.0;
   out_166049590352328040[22] = 0.0;
   out_166049590352328040[23] = 0.0;
   out_166049590352328040[24] = 0.0;
   out_166049590352328040[25] = 0.0;
   out_166049590352328040[26] = 0.0;
   out_166049590352328040[27] = 0.0;
   out_166049590352328040[28] = 0.0;
   out_166049590352328040[29] = 0.0;
   out_166049590352328040[30] = 0.0;
   out_166049590352328040[31] = 0.0;
   out_166049590352328040[32] = 0.0;
   out_166049590352328040[33] = 0.0;
   out_166049590352328040[34] = 0.0;
   out_166049590352328040[35] = 0.0;
   out_166049590352328040[36] = 0.0;
   out_166049590352328040[37] = 0.0;
   out_166049590352328040[38] = 1.0;
   out_166049590352328040[39] = 0.0;
   out_166049590352328040[40] = 0.0;
   out_166049590352328040[41] = 0.0;
   out_166049590352328040[42] = 0.0;
   out_166049590352328040[43] = 0.0;
   out_166049590352328040[44] = 0.0;
   out_166049590352328040[45] = 0.0;
   out_166049590352328040[46] = 0.0;
   out_166049590352328040[47] = 0.0;
   out_166049590352328040[48] = 0.0;
   out_166049590352328040[49] = 0.0;
   out_166049590352328040[50] = 0.0;
   out_166049590352328040[51] = 0.0;
   out_166049590352328040[52] = 0.0;
   out_166049590352328040[53] = 0.0;
   out_166049590352328040[54] = 0.0;
   out_166049590352328040[55] = 0.0;
   out_166049590352328040[56] = 0.0;
   out_166049590352328040[57] = 1.0;
   out_166049590352328040[58] = 0.0;
   out_166049590352328040[59] = 0.0;
   out_166049590352328040[60] = 0.0;
   out_166049590352328040[61] = 0.0;
   out_166049590352328040[62] = 0.0;
   out_166049590352328040[63] = 0.0;
   out_166049590352328040[64] = 0.0;
   out_166049590352328040[65] = 0.0;
   out_166049590352328040[66] = 0.0;
   out_166049590352328040[67] = 0.0;
   out_166049590352328040[68] = 0.0;
   out_166049590352328040[69] = 0.0;
   out_166049590352328040[70] = 0.0;
   out_166049590352328040[71] = 0.0;
   out_166049590352328040[72] = 0.0;
   out_166049590352328040[73] = 0.0;
   out_166049590352328040[74] = 0.0;
   out_166049590352328040[75] = 0.0;
   out_166049590352328040[76] = 1.0;
   out_166049590352328040[77] = 0.0;
   out_166049590352328040[78] = 0.0;
   out_166049590352328040[79] = 0.0;
   out_166049590352328040[80] = 0.0;
   out_166049590352328040[81] = 0.0;
   out_166049590352328040[82] = 0.0;
   out_166049590352328040[83] = 0.0;
   out_166049590352328040[84] = 0.0;
   out_166049590352328040[85] = 0.0;
   out_166049590352328040[86] = 0.0;
   out_166049590352328040[87] = 0.0;
   out_166049590352328040[88] = 0.0;
   out_166049590352328040[89] = 0.0;
   out_166049590352328040[90] = 0.0;
   out_166049590352328040[91] = 0.0;
   out_166049590352328040[92] = 0.0;
   out_166049590352328040[93] = 0.0;
   out_166049590352328040[94] = 0.0;
   out_166049590352328040[95] = 1.0;
   out_166049590352328040[96] = 0.0;
   out_166049590352328040[97] = 0.0;
   out_166049590352328040[98] = 0.0;
   out_166049590352328040[99] = 0.0;
   out_166049590352328040[100] = 0.0;
   out_166049590352328040[101] = 0.0;
   out_166049590352328040[102] = 0.0;
   out_166049590352328040[103] = 0.0;
   out_166049590352328040[104] = 0.0;
   out_166049590352328040[105] = 0.0;
   out_166049590352328040[106] = 0.0;
   out_166049590352328040[107] = 0.0;
   out_166049590352328040[108] = 0.0;
   out_166049590352328040[109] = 0.0;
   out_166049590352328040[110] = 0.0;
   out_166049590352328040[111] = 0.0;
   out_166049590352328040[112] = 0.0;
   out_166049590352328040[113] = 0.0;
   out_166049590352328040[114] = 1.0;
   out_166049590352328040[115] = 0.0;
   out_166049590352328040[116] = 0.0;
   out_166049590352328040[117] = 0.0;
   out_166049590352328040[118] = 0.0;
   out_166049590352328040[119] = 0.0;
   out_166049590352328040[120] = 0.0;
   out_166049590352328040[121] = 0.0;
   out_166049590352328040[122] = 0.0;
   out_166049590352328040[123] = 0.0;
   out_166049590352328040[124] = 0.0;
   out_166049590352328040[125] = 0.0;
   out_166049590352328040[126] = 0.0;
   out_166049590352328040[127] = 0.0;
   out_166049590352328040[128] = 0.0;
   out_166049590352328040[129] = 0.0;
   out_166049590352328040[130] = 0.0;
   out_166049590352328040[131] = 0.0;
   out_166049590352328040[132] = 0.0;
   out_166049590352328040[133] = 1.0;
   out_166049590352328040[134] = 0.0;
   out_166049590352328040[135] = 0.0;
   out_166049590352328040[136] = 0.0;
   out_166049590352328040[137] = 0.0;
   out_166049590352328040[138] = 0.0;
   out_166049590352328040[139] = 0.0;
   out_166049590352328040[140] = 0.0;
   out_166049590352328040[141] = 0.0;
   out_166049590352328040[142] = 0.0;
   out_166049590352328040[143] = 0.0;
   out_166049590352328040[144] = 0.0;
   out_166049590352328040[145] = 0.0;
   out_166049590352328040[146] = 0.0;
   out_166049590352328040[147] = 0.0;
   out_166049590352328040[148] = 0.0;
   out_166049590352328040[149] = 0.0;
   out_166049590352328040[150] = 0.0;
   out_166049590352328040[151] = 0.0;
   out_166049590352328040[152] = 1.0;
   out_166049590352328040[153] = 0.0;
   out_166049590352328040[154] = 0.0;
   out_166049590352328040[155] = 0.0;
   out_166049590352328040[156] = 0.0;
   out_166049590352328040[157] = 0.0;
   out_166049590352328040[158] = 0.0;
   out_166049590352328040[159] = 0.0;
   out_166049590352328040[160] = 0.0;
   out_166049590352328040[161] = 0.0;
   out_166049590352328040[162] = 0.0;
   out_166049590352328040[163] = 0.0;
   out_166049590352328040[164] = 0.0;
   out_166049590352328040[165] = 0.0;
   out_166049590352328040[166] = 0.0;
   out_166049590352328040[167] = 0.0;
   out_166049590352328040[168] = 0.0;
   out_166049590352328040[169] = 0.0;
   out_166049590352328040[170] = 0.0;
   out_166049590352328040[171] = 1.0;
   out_166049590352328040[172] = 0.0;
   out_166049590352328040[173] = 0.0;
   out_166049590352328040[174] = 0.0;
   out_166049590352328040[175] = 0.0;
   out_166049590352328040[176] = 0.0;
   out_166049590352328040[177] = 0.0;
   out_166049590352328040[178] = 0.0;
   out_166049590352328040[179] = 0.0;
   out_166049590352328040[180] = 0.0;
   out_166049590352328040[181] = 0.0;
   out_166049590352328040[182] = 0.0;
   out_166049590352328040[183] = 0.0;
   out_166049590352328040[184] = 0.0;
   out_166049590352328040[185] = 0.0;
   out_166049590352328040[186] = 0.0;
   out_166049590352328040[187] = 0.0;
   out_166049590352328040[188] = 0.0;
   out_166049590352328040[189] = 0.0;
   out_166049590352328040[190] = 1.0;
   out_166049590352328040[191] = 0.0;
   out_166049590352328040[192] = 0.0;
   out_166049590352328040[193] = 0.0;
   out_166049590352328040[194] = 0.0;
   out_166049590352328040[195] = 0.0;
   out_166049590352328040[196] = 0.0;
   out_166049590352328040[197] = 0.0;
   out_166049590352328040[198] = 0.0;
   out_166049590352328040[199] = 0.0;
   out_166049590352328040[200] = 0.0;
   out_166049590352328040[201] = 0.0;
   out_166049590352328040[202] = 0.0;
   out_166049590352328040[203] = 0.0;
   out_166049590352328040[204] = 0.0;
   out_166049590352328040[205] = 0.0;
   out_166049590352328040[206] = 0.0;
   out_166049590352328040[207] = 0.0;
   out_166049590352328040[208] = 0.0;
   out_166049590352328040[209] = 1.0;
   out_166049590352328040[210] = 0.0;
   out_166049590352328040[211] = 0.0;
   out_166049590352328040[212] = 0.0;
   out_166049590352328040[213] = 0.0;
   out_166049590352328040[214] = 0.0;
   out_166049590352328040[215] = 0.0;
   out_166049590352328040[216] = 0.0;
   out_166049590352328040[217] = 0.0;
   out_166049590352328040[218] = 0.0;
   out_166049590352328040[219] = 0.0;
   out_166049590352328040[220] = 0.0;
   out_166049590352328040[221] = 0.0;
   out_166049590352328040[222] = 0.0;
   out_166049590352328040[223] = 0.0;
   out_166049590352328040[224] = 0.0;
   out_166049590352328040[225] = 0.0;
   out_166049590352328040[226] = 0.0;
   out_166049590352328040[227] = 0.0;
   out_166049590352328040[228] = 1.0;
   out_166049590352328040[229] = 0.0;
   out_166049590352328040[230] = 0.0;
   out_166049590352328040[231] = 0.0;
   out_166049590352328040[232] = 0.0;
   out_166049590352328040[233] = 0.0;
   out_166049590352328040[234] = 0.0;
   out_166049590352328040[235] = 0.0;
   out_166049590352328040[236] = 0.0;
   out_166049590352328040[237] = 0.0;
   out_166049590352328040[238] = 0.0;
   out_166049590352328040[239] = 0.0;
   out_166049590352328040[240] = 0.0;
   out_166049590352328040[241] = 0.0;
   out_166049590352328040[242] = 0.0;
   out_166049590352328040[243] = 0.0;
   out_166049590352328040[244] = 0.0;
   out_166049590352328040[245] = 0.0;
   out_166049590352328040[246] = 0.0;
   out_166049590352328040[247] = 1.0;
   out_166049590352328040[248] = 0.0;
   out_166049590352328040[249] = 0.0;
   out_166049590352328040[250] = 0.0;
   out_166049590352328040[251] = 0.0;
   out_166049590352328040[252] = 0.0;
   out_166049590352328040[253] = 0.0;
   out_166049590352328040[254] = 0.0;
   out_166049590352328040[255] = 0.0;
   out_166049590352328040[256] = 0.0;
   out_166049590352328040[257] = 0.0;
   out_166049590352328040[258] = 0.0;
   out_166049590352328040[259] = 0.0;
   out_166049590352328040[260] = 0.0;
   out_166049590352328040[261] = 0.0;
   out_166049590352328040[262] = 0.0;
   out_166049590352328040[263] = 0.0;
   out_166049590352328040[264] = 0.0;
   out_166049590352328040[265] = 0.0;
   out_166049590352328040[266] = 1.0;
   out_166049590352328040[267] = 0.0;
   out_166049590352328040[268] = 0.0;
   out_166049590352328040[269] = 0.0;
   out_166049590352328040[270] = 0.0;
   out_166049590352328040[271] = 0.0;
   out_166049590352328040[272] = 0.0;
   out_166049590352328040[273] = 0.0;
   out_166049590352328040[274] = 0.0;
   out_166049590352328040[275] = 0.0;
   out_166049590352328040[276] = 0.0;
   out_166049590352328040[277] = 0.0;
   out_166049590352328040[278] = 0.0;
   out_166049590352328040[279] = 0.0;
   out_166049590352328040[280] = 0.0;
   out_166049590352328040[281] = 0.0;
   out_166049590352328040[282] = 0.0;
   out_166049590352328040[283] = 0.0;
   out_166049590352328040[284] = 0.0;
   out_166049590352328040[285] = 1.0;
   out_166049590352328040[286] = 0.0;
   out_166049590352328040[287] = 0.0;
   out_166049590352328040[288] = 0.0;
   out_166049590352328040[289] = 0.0;
   out_166049590352328040[290] = 0.0;
   out_166049590352328040[291] = 0.0;
   out_166049590352328040[292] = 0.0;
   out_166049590352328040[293] = 0.0;
   out_166049590352328040[294] = 0.0;
   out_166049590352328040[295] = 0.0;
   out_166049590352328040[296] = 0.0;
   out_166049590352328040[297] = 0.0;
   out_166049590352328040[298] = 0.0;
   out_166049590352328040[299] = 0.0;
   out_166049590352328040[300] = 0.0;
   out_166049590352328040[301] = 0.0;
   out_166049590352328040[302] = 0.0;
   out_166049590352328040[303] = 0.0;
   out_166049590352328040[304] = 1.0;
   out_166049590352328040[305] = 0.0;
   out_166049590352328040[306] = 0.0;
   out_166049590352328040[307] = 0.0;
   out_166049590352328040[308] = 0.0;
   out_166049590352328040[309] = 0.0;
   out_166049590352328040[310] = 0.0;
   out_166049590352328040[311] = 0.0;
   out_166049590352328040[312] = 0.0;
   out_166049590352328040[313] = 0.0;
   out_166049590352328040[314] = 0.0;
   out_166049590352328040[315] = 0.0;
   out_166049590352328040[316] = 0.0;
   out_166049590352328040[317] = 0.0;
   out_166049590352328040[318] = 0.0;
   out_166049590352328040[319] = 0.0;
   out_166049590352328040[320] = 0.0;
   out_166049590352328040[321] = 0.0;
   out_166049590352328040[322] = 0.0;
   out_166049590352328040[323] = 1.0;
}
void f_fun(double *state, double dt, double *out_6803389042554360622) {
   out_6803389042554360622[0] = atan2((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), -(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]));
   out_6803389042554360622[1] = asin(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]));
   out_6803389042554360622[2] = atan2(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), -(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]));
   out_6803389042554360622[3] = dt*state[12] + state[3];
   out_6803389042554360622[4] = dt*state[13] + state[4];
   out_6803389042554360622[5] = dt*state[14] + state[5];
   out_6803389042554360622[6] = state[6];
   out_6803389042554360622[7] = state[7];
   out_6803389042554360622[8] = state[8];
   out_6803389042554360622[9] = state[9];
   out_6803389042554360622[10] = state[10];
   out_6803389042554360622[11] = state[11];
   out_6803389042554360622[12] = state[12];
   out_6803389042554360622[13] = state[13];
   out_6803389042554360622[14] = state[14];
   out_6803389042554360622[15] = state[15];
   out_6803389042554360622[16] = state[16];
   out_6803389042554360622[17] = state[17];
}
void F_fun(double *state, double dt, double *out_7444285077001022526) {
   out_7444285077001022526[0] = ((-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*cos(state[0])*cos(state[1]) - sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*cos(state[0])*cos(state[1]) - sin(dt*state[6])*sin(state[0])*cos(dt*state[7])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_7444285077001022526[1] = ((-sin(dt*state[6])*sin(dt*state[8]) - sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*cos(state[1]) - (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*sin(state[1]) - sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(state[0]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*sin(state[1]) + (-sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) + sin(dt*state[8])*cos(dt*state[6]))*cos(state[1]) - sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(state[0]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_7444285077001022526[2] = 0;
   out_7444285077001022526[3] = 0;
   out_7444285077001022526[4] = 0;
   out_7444285077001022526[5] = 0;
   out_7444285077001022526[6] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(dt*cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) - dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_7444285077001022526[7] = (-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[6])*sin(dt*state[7])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[6])*sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) - dt*sin(dt*state[6])*sin(state[1])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + (-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))*(-dt*sin(dt*state[7])*cos(dt*state[6])*cos(state[0])*cos(state[1]) + dt*sin(dt*state[8])*sin(state[0])*cos(dt*state[6])*cos(dt*state[7])*cos(state[1]) - dt*sin(state[1])*cos(dt*state[6])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_7444285077001022526[8] = ((dt*sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + dt*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (dt*sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]))*(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2)) + ((dt*sin(dt*state[6])*sin(dt*state[8]) + dt*sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (-dt*sin(dt*state[6])*cos(dt*state[8]) + dt*sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]))*(-(sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) + (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) - sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/(pow(-(sin(dt*state[6])*sin(dt*state[8]) + sin(dt*state[7])*cos(dt*state[6])*cos(dt*state[8]))*sin(state[1]) + (-sin(dt*state[6])*cos(dt*state[8]) + sin(dt*state[7])*sin(dt*state[8])*cos(dt*state[6]))*sin(state[0])*cos(state[1]) + cos(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2) + pow((sin(dt*state[6])*sin(dt*state[7])*sin(dt*state[8]) + cos(dt*state[6])*cos(dt*state[8]))*sin(state[0])*cos(state[1]) - (sin(dt*state[6])*sin(dt*state[7])*cos(dt*state[8]) - sin(dt*state[8])*cos(dt*state[6]))*sin(state[1]) + sin(dt*state[6])*cos(dt*state[7])*cos(state[0])*cos(state[1]), 2));
   out_7444285077001022526[9] = 0;
   out_7444285077001022526[10] = 0;
   out_7444285077001022526[11] = 0;
   out_7444285077001022526[12] = 0;
   out_7444285077001022526[13] = 0;
   out_7444285077001022526[14] = 0;
   out_7444285077001022526[15] = 0;
   out_7444285077001022526[16] = 0;
   out_7444285077001022526[17] = 0;
   out_7444285077001022526[18] = (-sin(dt*state[7])*sin(state[0])*cos(state[1]) - sin(dt*state[8])*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_7444285077001022526[19] = (-sin(dt*state[7])*sin(state[1])*cos(state[0]) + sin(dt*state[8])*sin(state[0])*sin(state[1])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_7444285077001022526[20] = 0;
   out_7444285077001022526[21] = 0;
   out_7444285077001022526[22] = 0;
   out_7444285077001022526[23] = 0;
   out_7444285077001022526[24] = 0;
   out_7444285077001022526[25] = (dt*sin(dt*state[7])*sin(dt*state[8])*sin(state[0])*cos(state[1]) - dt*sin(dt*state[7])*sin(state[1])*cos(dt*state[8]) + dt*cos(dt*state[7])*cos(state[0])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_7444285077001022526[26] = (-dt*sin(dt*state[8])*sin(state[1])*cos(dt*state[7]) - dt*sin(state[0])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/sqrt(1 - pow(sin(dt*state[7])*cos(state[0])*cos(state[1]) - sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1]) + sin(state[1])*cos(dt*state[7])*cos(dt*state[8]), 2));
   out_7444285077001022526[27] = 0;
   out_7444285077001022526[28] = 0;
   out_7444285077001022526[29] = 0;
   out_7444285077001022526[30] = 0;
   out_7444285077001022526[31] = 0;
   out_7444285077001022526[32] = 0;
   out_7444285077001022526[33] = 0;
   out_7444285077001022526[34] = 0;
   out_7444285077001022526[35] = 0;
   out_7444285077001022526[36] = ((sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_7444285077001022526[37] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-sin(dt*state[7])*sin(state[2])*cos(state[0])*cos(state[1]) + sin(dt*state[8])*sin(state[0])*sin(state[2])*cos(dt*state[7])*cos(state[1]) - sin(state[1])*sin(state[2])*cos(dt*state[7])*cos(dt*state[8]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(-sin(dt*state[7])*cos(state[0])*cos(state[1])*cos(state[2]) + sin(dt*state[8])*sin(state[0])*cos(dt*state[7])*cos(state[1])*cos(state[2]) - sin(state[1])*cos(dt*state[7])*cos(dt*state[8])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_7444285077001022526[38] = ((-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (-sin(state[0])*sin(state[1])*sin(state[2]) - cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_7444285077001022526[39] = 0;
   out_7444285077001022526[40] = 0;
   out_7444285077001022526[41] = 0;
   out_7444285077001022526[42] = 0;
   out_7444285077001022526[43] = (-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))*(dt*(sin(state[0])*cos(state[2]) - sin(state[1])*sin(state[2])*cos(state[0]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*sin(state[2])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + ((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))*(dt*(-sin(state[0])*sin(state[2]) - sin(state[1])*cos(state[0])*cos(state[2]))*cos(dt*state[7]) - dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[7])*sin(dt*state[8]) - dt*sin(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_7444285077001022526[44] = (dt*(sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*sin(state[2])*cos(dt*state[7])*cos(state[1]))*(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2)) + (dt*(sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*cos(dt*state[7])*cos(dt*state[8]) - dt*sin(dt*state[8])*cos(dt*state[7])*cos(state[1])*cos(state[2]))*((-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) - (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) - sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]))/(pow(-(sin(state[0])*sin(state[2]) + sin(state[1])*cos(state[0])*cos(state[2]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*cos(state[2]) - sin(state[2])*cos(state[0]))*sin(dt*state[8])*cos(dt*state[7]) + cos(dt*state[7])*cos(dt*state[8])*cos(state[1])*cos(state[2]), 2) + pow(-(-sin(state[0])*cos(state[2]) + sin(state[1])*sin(state[2])*cos(state[0]))*sin(dt*state[7]) + (sin(state[0])*sin(state[1])*sin(state[2]) + cos(state[0])*cos(state[2]))*sin(dt*state[8])*cos(dt*state[7]) + sin(state[2])*cos(dt*state[7])*cos(dt*state[8])*cos(state[1]), 2));
   out_7444285077001022526[45] = 0;
   out_7444285077001022526[46] = 0;
   out_7444285077001022526[47] = 0;
   out_7444285077001022526[48] = 0;
   out_7444285077001022526[49] = 0;
   out_7444285077001022526[50] = 0;
   out_7444285077001022526[51] = 0;
   out_7444285077001022526[52] = 0;
   out_7444285077001022526[53] = 0;
   out_7444285077001022526[54] = 0;
   out_7444285077001022526[55] = 0;
   out_7444285077001022526[56] = 0;
   out_7444285077001022526[57] = 1;
   out_7444285077001022526[58] = 0;
   out_7444285077001022526[59] = 0;
   out_7444285077001022526[60] = 0;
   out_7444285077001022526[61] = 0;
   out_7444285077001022526[62] = 0;
   out_7444285077001022526[63] = 0;
   out_7444285077001022526[64] = 0;
   out_7444285077001022526[65] = 0;
   out_7444285077001022526[66] = dt;
   out_7444285077001022526[67] = 0;
   out_7444285077001022526[68] = 0;
   out_7444285077001022526[69] = 0;
   out_7444285077001022526[70] = 0;
   out_7444285077001022526[71] = 0;
   out_7444285077001022526[72] = 0;
   out_7444285077001022526[73] = 0;
   out_7444285077001022526[74] = 0;
   out_7444285077001022526[75] = 0;
   out_7444285077001022526[76] = 1;
   out_7444285077001022526[77] = 0;
   out_7444285077001022526[78] = 0;
   out_7444285077001022526[79] = 0;
   out_7444285077001022526[80] = 0;
   out_7444285077001022526[81] = 0;
   out_7444285077001022526[82] = 0;
   out_7444285077001022526[83] = 0;
   out_7444285077001022526[84] = 0;
   out_7444285077001022526[85] = dt;
   out_7444285077001022526[86] = 0;
   out_7444285077001022526[87] = 0;
   out_7444285077001022526[88] = 0;
   out_7444285077001022526[89] = 0;
   out_7444285077001022526[90] = 0;
   out_7444285077001022526[91] = 0;
   out_7444285077001022526[92] = 0;
   out_7444285077001022526[93] = 0;
   out_7444285077001022526[94] = 0;
   out_7444285077001022526[95] = 1;
   out_7444285077001022526[96] = 0;
   out_7444285077001022526[97] = 0;
   out_7444285077001022526[98] = 0;
   out_7444285077001022526[99] = 0;
   out_7444285077001022526[100] = 0;
   out_7444285077001022526[101] = 0;
   out_7444285077001022526[102] = 0;
   out_7444285077001022526[103] = 0;
   out_7444285077001022526[104] = dt;
   out_7444285077001022526[105] = 0;
   out_7444285077001022526[106] = 0;
   out_7444285077001022526[107] = 0;
   out_7444285077001022526[108] = 0;
   out_7444285077001022526[109] = 0;
   out_7444285077001022526[110] = 0;
   out_7444285077001022526[111] = 0;
   out_7444285077001022526[112] = 0;
   out_7444285077001022526[113] = 0;
   out_7444285077001022526[114] = 1;
   out_7444285077001022526[115] = 0;
   out_7444285077001022526[116] = 0;
   out_7444285077001022526[117] = 0;
   out_7444285077001022526[118] = 0;
   out_7444285077001022526[119] = 0;
   out_7444285077001022526[120] = 0;
   out_7444285077001022526[121] = 0;
   out_7444285077001022526[122] = 0;
   out_7444285077001022526[123] = 0;
   out_7444285077001022526[124] = 0;
   out_7444285077001022526[125] = 0;
   out_7444285077001022526[126] = 0;
   out_7444285077001022526[127] = 0;
   out_7444285077001022526[128] = 0;
   out_7444285077001022526[129] = 0;
   out_7444285077001022526[130] = 0;
   out_7444285077001022526[131] = 0;
   out_7444285077001022526[132] = 0;
   out_7444285077001022526[133] = 1;
   out_7444285077001022526[134] = 0;
   out_7444285077001022526[135] = 0;
   out_7444285077001022526[136] = 0;
   out_7444285077001022526[137] = 0;
   out_7444285077001022526[138] = 0;
   out_7444285077001022526[139] = 0;
   out_7444285077001022526[140] = 0;
   out_7444285077001022526[141] = 0;
   out_7444285077001022526[142] = 0;
   out_7444285077001022526[143] = 0;
   out_7444285077001022526[144] = 0;
   out_7444285077001022526[145] = 0;
   out_7444285077001022526[146] = 0;
   out_7444285077001022526[147] = 0;
   out_7444285077001022526[148] = 0;
   out_7444285077001022526[149] = 0;
   out_7444285077001022526[150] = 0;
   out_7444285077001022526[151] = 0;
   out_7444285077001022526[152] = 1;
   out_7444285077001022526[153] = 0;
   out_7444285077001022526[154] = 0;
   out_7444285077001022526[155] = 0;
   out_7444285077001022526[156] = 0;
   out_7444285077001022526[157] = 0;
   out_7444285077001022526[158] = 0;
   out_7444285077001022526[159] = 0;
   out_7444285077001022526[160] = 0;
   out_7444285077001022526[161] = 0;
   out_7444285077001022526[162] = 0;
   out_7444285077001022526[163] = 0;
   out_7444285077001022526[164] = 0;
   out_7444285077001022526[165] = 0;
   out_7444285077001022526[166] = 0;
   out_7444285077001022526[167] = 0;
   out_7444285077001022526[168] = 0;
   out_7444285077001022526[169] = 0;
   out_7444285077001022526[170] = 0;
   out_7444285077001022526[171] = 1;
   out_7444285077001022526[172] = 0;
   out_7444285077001022526[173] = 0;
   out_7444285077001022526[174] = 0;
   out_7444285077001022526[175] = 0;
   out_7444285077001022526[176] = 0;
   out_7444285077001022526[177] = 0;
   out_7444285077001022526[178] = 0;
   out_7444285077001022526[179] = 0;
   out_7444285077001022526[180] = 0;
   out_7444285077001022526[181] = 0;
   out_7444285077001022526[182] = 0;
   out_7444285077001022526[183] = 0;
   out_7444285077001022526[184] = 0;
   out_7444285077001022526[185] = 0;
   out_7444285077001022526[186] = 0;
   out_7444285077001022526[187] = 0;
   out_7444285077001022526[188] = 0;
   out_7444285077001022526[189] = 0;
   out_7444285077001022526[190] = 1;
   out_7444285077001022526[191] = 0;
   out_7444285077001022526[192] = 0;
   out_7444285077001022526[193] = 0;
   out_7444285077001022526[194] = 0;
   out_7444285077001022526[195] = 0;
   out_7444285077001022526[196] = 0;
   out_7444285077001022526[197] = 0;
   out_7444285077001022526[198] = 0;
   out_7444285077001022526[199] = 0;
   out_7444285077001022526[200] = 0;
   out_7444285077001022526[201] = 0;
   out_7444285077001022526[202] = 0;
   out_7444285077001022526[203] = 0;
   out_7444285077001022526[204] = 0;
   out_7444285077001022526[205] = 0;
   out_7444285077001022526[206] = 0;
   out_7444285077001022526[207] = 0;
   out_7444285077001022526[208] = 0;
   out_7444285077001022526[209] = 1;
   out_7444285077001022526[210] = 0;
   out_7444285077001022526[211] = 0;
   out_7444285077001022526[212] = 0;
   out_7444285077001022526[213] = 0;
   out_7444285077001022526[214] = 0;
   out_7444285077001022526[215] = 0;
   out_7444285077001022526[216] = 0;
   out_7444285077001022526[217] = 0;
   out_7444285077001022526[218] = 0;
   out_7444285077001022526[219] = 0;
   out_7444285077001022526[220] = 0;
   out_7444285077001022526[221] = 0;
   out_7444285077001022526[222] = 0;
   out_7444285077001022526[223] = 0;
   out_7444285077001022526[224] = 0;
   out_7444285077001022526[225] = 0;
   out_7444285077001022526[226] = 0;
   out_7444285077001022526[227] = 0;
   out_7444285077001022526[228] = 1;
   out_7444285077001022526[229] = 0;
   out_7444285077001022526[230] = 0;
   out_7444285077001022526[231] = 0;
   out_7444285077001022526[232] = 0;
   out_7444285077001022526[233] = 0;
   out_7444285077001022526[234] = 0;
   out_7444285077001022526[235] = 0;
   out_7444285077001022526[236] = 0;
   out_7444285077001022526[237] = 0;
   out_7444285077001022526[238] = 0;
   out_7444285077001022526[239] = 0;
   out_7444285077001022526[240] = 0;
   out_7444285077001022526[241] = 0;
   out_7444285077001022526[242] = 0;
   out_7444285077001022526[243] = 0;
   out_7444285077001022526[244] = 0;
   out_7444285077001022526[245] = 0;
   out_7444285077001022526[246] = 0;
   out_7444285077001022526[247] = 1;
   out_7444285077001022526[248] = 0;
   out_7444285077001022526[249] = 0;
   out_7444285077001022526[250] = 0;
   out_7444285077001022526[251] = 0;
   out_7444285077001022526[252] = 0;
   out_7444285077001022526[253] = 0;
   out_7444285077001022526[254] = 0;
   out_7444285077001022526[255] = 0;
   out_7444285077001022526[256] = 0;
   out_7444285077001022526[257] = 0;
   out_7444285077001022526[258] = 0;
   out_7444285077001022526[259] = 0;
   out_7444285077001022526[260] = 0;
   out_7444285077001022526[261] = 0;
   out_7444285077001022526[262] = 0;
   out_7444285077001022526[263] = 0;
   out_7444285077001022526[264] = 0;
   out_7444285077001022526[265] = 0;
   out_7444285077001022526[266] = 1;
   out_7444285077001022526[267] = 0;
   out_7444285077001022526[268] = 0;
   out_7444285077001022526[269] = 0;
   out_7444285077001022526[270] = 0;
   out_7444285077001022526[271] = 0;
   out_7444285077001022526[272] = 0;
   out_7444285077001022526[273] = 0;
   out_7444285077001022526[274] = 0;
   out_7444285077001022526[275] = 0;
   out_7444285077001022526[276] = 0;
   out_7444285077001022526[277] = 0;
   out_7444285077001022526[278] = 0;
   out_7444285077001022526[279] = 0;
   out_7444285077001022526[280] = 0;
   out_7444285077001022526[281] = 0;
   out_7444285077001022526[282] = 0;
   out_7444285077001022526[283] = 0;
   out_7444285077001022526[284] = 0;
   out_7444285077001022526[285] = 1;
   out_7444285077001022526[286] = 0;
   out_7444285077001022526[287] = 0;
   out_7444285077001022526[288] = 0;
   out_7444285077001022526[289] = 0;
   out_7444285077001022526[290] = 0;
   out_7444285077001022526[291] = 0;
   out_7444285077001022526[292] = 0;
   out_7444285077001022526[293] = 0;
   out_7444285077001022526[294] = 0;
   out_7444285077001022526[295] = 0;
   out_7444285077001022526[296] = 0;
   out_7444285077001022526[297] = 0;
   out_7444285077001022526[298] = 0;
   out_7444285077001022526[299] = 0;
   out_7444285077001022526[300] = 0;
   out_7444285077001022526[301] = 0;
   out_7444285077001022526[302] = 0;
   out_7444285077001022526[303] = 0;
   out_7444285077001022526[304] = 1;
   out_7444285077001022526[305] = 0;
   out_7444285077001022526[306] = 0;
   out_7444285077001022526[307] = 0;
   out_7444285077001022526[308] = 0;
   out_7444285077001022526[309] = 0;
   out_7444285077001022526[310] = 0;
   out_7444285077001022526[311] = 0;
   out_7444285077001022526[312] = 0;
   out_7444285077001022526[313] = 0;
   out_7444285077001022526[314] = 0;
   out_7444285077001022526[315] = 0;
   out_7444285077001022526[316] = 0;
   out_7444285077001022526[317] = 0;
   out_7444285077001022526[318] = 0;
   out_7444285077001022526[319] = 0;
   out_7444285077001022526[320] = 0;
   out_7444285077001022526[321] = 0;
   out_7444285077001022526[322] = 0;
   out_7444285077001022526[323] = 1;
}
void h_4(double *state, double *unused, double *out_1307537159848172269) {
   out_1307537159848172269[0] = state[6] + state[9];
   out_1307537159848172269[1] = state[7] + state[10];
   out_1307537159848172269[2] = state[8] + state[11];
}
void H_4(double *state, double *unused, double *out_9110411256410149382) {
   out_9110411256410149382[0] = 0;
   out_9110411256410149382[1] = 0;
   out_9110411256410149382[2] = 0;
   out_9110411256410149382[3] = 0;
   out_9110411256410149382[4] = 0;
   out_9110411256410149382[5] = 0;
   out_9110411256410149382[6] = 1;
   out_9110411256410149382[7] = 0;
   out_9110411256410149382[8] = 0;
   out_9110411256410149382[9] = 1;
   out_9110411256410149382[10] = 0;
   out_9110411256410149382[11] = 0;
   out_9110411256410149382[12] = 0;
   out_9110411256410149382[13] = 0;
   out_9110411256410149382[14] = 0;
   out_9110411256410149382[15] = 0;
   out_9110411256410149382[16] = 0;
   out_9110411256410149382[17] = 0;
   out_9110411256410149382[18] = 0;
   out_9110411256410149382[19] = 0;
   out_9110411256410149382[20] = 0;
   out_9110411256410149382[21] = 0;
   out_9110411256410149382[22] = 0;
   out_9110411256410149382[23] = 0;
   out_9110411256410149382[24] = 0;
   out_9110411256410149382[25] = 1;
   out_9110411256410149382[26] = 0;
   out_9110411256410149382[27] = 0;
   out_9110411256410149382[28] = 1;
   out_9110411256410149382[29] = 0;
   out_9110411256410149382[30] = 0;
   out_9110411256410149382[31] = 0;
   out_9110411256410149382[32] = 0;
   out_9110411256410149382[33] = 0;
   out_9110411256410149382[34] = 0;
   out_9110411256410149382[35] = 0;
   out_9110411256410149382[36] = 0;
   out_9110411256410149382[37] = 0;
   out_9110411256410149382[38] = 0;
   out_9110411256410149382[39] = 0;
   out_9110411256410149382[40] = 0;
   out_9110411256410149382[41] = 0;
   out_9110411256410149382[42] = 0;
   out_9110411256410149382[43] = 0;
   out_9110411256410149382[44] = 1;
   out_9110411256410149382[45] = 0;
   out_9110411256410149382[46] = 0;
   out_9110411256410149382[47] = 1;
   out_9110411256410149382[48] = 0;
   out_9110411256410149382[49] = 0;
   out_9110411256410149382[50] = 0;
   out_9110411256410149382[51] = 0;
   out_9110411256410149382[52] = 0;
   out_9110411256410149382[53] = 0;
}
void h_10(double *state, double *unused, double *out_7629708242226541836) {
   out_7629708242226541836[0] = 9.8100000000000005*sin(state[1]) - state[4]*state[8] + state[5]*state[7] + state[12] + state[15];
   out_7629708242226541836[1] = -9.8100000000000005*sin(state[0])*cos(state[1]) + state[3]*state[8] - state[5]*state[6] + state[13] + state[16];
   out_7629708242226541836[2] = -9.8100000000000005*cos(state[0])*cos(state[1]) - state[3]*state[7] + state[4]*state[6] + state[14] + state[17];
}
void H_10(double *state, double *unused, double *out_859716409343433017) {
   out_859716409343433017[0] = 0;
   out_859716409343433017[1] = 9.8100000000000005*cos(state[1]);
   out_859716409343433017[2] = 0;
   out_859716409343433017[3] = 0;
   out_859716409343433017[4] = -state[8];
   out_859716409343433017[5] = state[7];
   out_859716409343433017[6] = 0;
   out_859716409343433017[7] = state[5];
   out_859716409343433017[8] = -state[4];
   out_859716409343433017[9] = 0;
   out_859716409343433017[10] = 0;
   out_859716409343433017[11] = 0;
   out_859716409343433017[12] = 1;
   out_859716409343433017[13] = 0;
   out_859716409343433017[14] = 0;
   out_859716409343433017[15] = 1;
   out_859716409343433017[16] = 0;
   out_859716409343433017[17] = 0;
   out_859716409343433017[18] = -9.8100000000000005*cos(state[0])*cos(state[1]);
   out_859716409343433017[19] = 9.8100000000000005*sin(state[0])*sin(state[1]);
   out_859716409343433017[20] = 0;
   out_859716409343433017[21] = state[8];
   out_859716409343433017[22] = 0;
   out_859716409343433017[23] = -state[6];
   out_859716409343433017[24] = -state[5];
   out_859716409343433017[25] = 0;
   out_859716409343433017[26] = state[3];
   out_859716409343433017[27] = 0;
   out_859716409343433017[28] = 0;
   out_859716409343433017[29] = 0;
   out_859716409343433017[30] = 0;
   out_859716409343433017[31] = 1;
   out_859716409343433017[32] = 0;
   out_859716409343433017[33] = 0;
   out_859716409343433017[34] = 1;
   out_859716409343433017[35] = 0;
   out_859716409343433017[36] = 9.8100000000000005*sin(state[0])*cos(state[1]);
   out_859716409343433017[37] = 9.8100000000000005*sin(state[1])*cos(state[0]);
   out_859716409343433017[38] = 0;
   out_859716409343433017[39] = -state[7];
   out_859716409343433017[40] = state[6];
   out_859716409343433017[41] = 0;
   out_859716409343433017[42] = state[4];
   out_859716409343433017[43] = -state[3];
   out_859716409343433017[44] = 0;
   out_859716409343433017[45] = 0;
   out_859716409343433017[46] = 0;
   out_859716409343433017[47] = 0;
   out_859716409343433017[48] = 0;
   out_859716409343433017[49] = 0;
   out_859716409343433017[50] = 1;
   out_859716409343433017[51] = 0;
   out_859716409343433017[52] = 0;
   out_859716409343433017[53] = 1;
}
void h_13(double *state, double *unused, double *out_2408723396678714707) {
   out_2408723396678714707[0] = state[3];
   out_2408723396678714707[1] = state[4];
   out_2408723396678714707[2] = state[5];
}
void H_13(double *state, double *unused, double *out_5898137431077816581) {
   out_5898137431077816581[0] = 0;
   out_5898137431077816581[1] = 0;
   out_5898137431077816581[2] = 0;
   out_5898137431077816581[3] = 1;
   out_5898137431077816581[4] = 0;
   out_5898137431077816581[5] = 0;
   out_5898137431077816581[6] = 0;
   out_5898137431077816581[7] = 0;
   out_5898137431077816581[8] = 0;
   out_5898137431077816581[9] = 0;
   out_5898137431077816581[10] = 0;
   out_5898137431077816581[11] = 0;
   out_5898137431077816581[12] = 0;
   out_5898137431077816581[13] = 0;
   out_5898137431077816581[14] = 0;
   out_5898137431077816581[15] = 0;
   out_5898137431077816581[16] = 0;
   out_5898137431077816581[17] = 0;
   out_5898137431077816581[18] = 0;
   out_5898137431077816581[19] = 0;
   out_5898137431077816581[20] = 0;
   out_5898137431077816581[21] = 0;
   out_5898137431077816581[22] = 1;
   out_5898137431077816581[23] = 0;
   out_5898137431077816581[24] = 0;
   out_5898137431077816581[25] = 0;
   out_5898137431077816581[26] = 0;
   out_5898137431077816581[27] = 0;
   out_5898137431077816581[28] = 0;
   out_5898137431077816581[29] = 0;
   out_5898137431077816581[30] = 0;
   out_5898137431077816581[31] = 0;
   out_5898137431077816581[32] = 0;
   out_5898137431077816581[33] = 0;
   out_5898137431077816581[34] = 0;
   out_5898137431077816581[35] = 0;
   out_5898137431077816581[36] = 0;
   out_5898137431077816581[37] = 0;
   out_5898137431077816581[38] = 0;
   out_5898137431077816581[39] = 0;
   out_5898137431077816581[40] = 0;
   out_5898137431077816581[41] = 1;
   out_5898137431077816581[42] = 0;
   out_5898137431077816581[43] = 0;
   out_5898137431077816581[44] = 0;
   out_5898137431077816581[45] = 0;
   out_5898137431077816581[46] = 0;
   out_5898137431077816581[47] = 0;
   out_5898137431077816581[48] = 0;
   out_5898137431077816581[49] = 0;
   out_5898137431077816581[50] = 0;
   out_5898137431077816581[51] = 0;
   out_5898137431077816581[52] = 0;
   out_5898137431077816581[53] = 0;
}
void h_14(double *state, double *unused, double *out_2449390016345453686) {
   out_2449390016345453686[0] = state[6];
   out_2449390016345453686[1] = state[7];
   out_2449390016345453686[2] = state[8];
}
void H_14(double *state, double *unused, double *out_5147170400070664853) {
   out_5147170400070664853[0] = 0;
   out_5147170400070664853[1] = 0;
   out_5147170400070664853[2] = 0;
   out_5147170400070664853[3] = 0;
   out_5147170400070664853[4] = 0;
   out_5147170400070664853[5] = 0;
   out_5147170400070664853[6] = 1;
   out_5147170400070664853[7] = 0;
   out_5147170400070664853[8] = 0;
   out_5147170400070664853[9] = 0;
   out_5147170400070664853[10] = 0;
   out_5147170400070664853[11] = 0;
   out_5147170400070664853[12] = 0;
   out_5147170400070664853[13] = 0;
   out_5147170400070664853[14] = 0;
   out_5147170400070664853[15] = 0;
   out_5147170400070664853[16] = 0;
   out_5147170400070664853[17] = 0;
   out_5147170400070664853[18] = 0;
   out_5147170400070664853[19] = 0;
   out_5147170400070664853[20] = 0;
   out_5147170400070664853[21] = 0;
   out_5147170400070664853[22] = 0;
   out_5147170400070664853[23] = 0;
   out_5147170400070664853[24] = 0;
   out_5147170400070664853[25] = 1;
   out_5147170400070664853[26] = 0;
   out_5147170400070664853[27] = 0;
   out_5147170400070664853[28] = 0;
   out_5147170400070664853[29] = 0;
   out_5147170400070664853[30] = 0;
   out_5147170400070664853[31] = 0;
   out_5147170400070664853[32] = 0;
   out_5147170400070664853[33] = 0;
   out_5147170400070664853[34] = 0;
   out_5147170400070664853[35] = 0;
   out_5147170400070664853[36] = 0;
   out_5147170400070664853[37] = 0;
   out_5147170400070664853[38] = 0;
   out_5147170400070664853[39] = 0;
   out_5147170400070664853[40] = 0;
   out_5147170400070664853[41] = 0;
   out_5147170400070664853[42] = 0;
   out_5147170400070664853[43] = 0;
   out_5147170400070664853[44] = 1;
   out_5147170400070664853[45] = 0;
   out_5147170400070664853[46] = 0;
   out_5147170400070664853[47] = 0;
   out_5147170400070664853[48] = 0;
   out_5147170400070664853[49] = 0;
   out_5147170400070664853[50] = 0;
   out_5147170400070664853[51] = 0;
   out_5147170400070664853[52] = 0;
   out_5147170400070664853[53] = 0;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void pose_update_4(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_4, H_4, NULL, in_z, in_R, in_ea, MAHA_THRESH_4);
}
void pose_update_10(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_10, H_10, NULL, in_z, in_R, in_ea, MAHA_THRESH_10);
}
void pose_update_13(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_13, H_13, NULL, in_z, in_R, in_ea, MAHA_THRESH_13);
}
void pose_update_14(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<3, 3, 0>(in_x, in_P, h_14, H_14, NULL, in_z, in_R, in_ea, MAHA_THRESH_14);
}
void pose_err_fun(double *nom_x, double *delta_x, double *out_8598184127918071130) {
  err_fun(nom_x, delta_x, out_8598184127918071130);
}
void pose_inv_err_fun(double *nom_x, double *true_x, double *out_7080697599154727565) {
  inv_err_fun(nom_x, true_x, out_7080697599154727565);
}
void pose_H_mod_fun(double *state, double *out_166049590352328040) {
  H_mod_fun(state, out_166049590352328040);
}
void pose_f_fun(double *state, double dt, double *out_6803389042554360622) {
  f_fun(state,  dt, out_6803389042554360622);
}
void pose_F_fun(double *state, double dt, double *out_7444285077001022526) {
  F_fun(state,  dt, out_7444285077001022526);
}
void pose_h_4(double *state, double *unused, double *out_1307537159848172269) {
  h_4(state, unused, out_1307537159848172269);
}
void pose_H_4(double *state, double *unused, double *out_9110411256410149382) {
  H_4(state, unused, out_9110411256410149382);
}
void pose_h_10(double *state, double *unused, double *out_7629708242226541836) {
  h_10(state, unused, out_7629708242226541836);
}
void pose_H_10(double *state, double *unused, double *out_859716409343433017) {
  H_10(state, unused, out_859716409343433017);
}
void pose_h_13(double *state, double *unused, double *out_2408723396678714707) {
  h_13(state, unused, out_2408723396678714707);
}
void pose_H_13(double *state, double *unused, double *out_5898137431077816581) {
  H_13(state, unused, out_5898137431077816581);
}
void pose_h_14(double *state, double *unused, double *out_2449390016345453686) {
  h_14(state, unused, out_2449390016345453686);
}
void pose_H_14(double *state, double *unused, double *out_5147170400070664853) {
  H_14(state, unused, out_5147170400070664853);
}
void pose_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
}

const EKF pose = {
  .name = "pose",
  .kinds = { 4, 10, 13, 14 },
  .feature_kinds = {  },
  .f_fun = pose_f_fun,
  .F_fun = pose_F_fun,
  .err_fun = pose_err_fun,
  .inv_err_fun = pose_inv_err_fun,
  .H_mod_fun = pose_H_mod_fun,
  .predict = pose_predict,
  .hs = {
    { 4, pose_h_4 },
    { 10, pose_h_10 },
    { 13, pose_h_13 },
    { 14, pose_h_14 },
  },
  .Hs = {
    { 4, pose_H_4 },
    { 10, pose_H_10 },
    { 13, pose_H_13 },
    { 14, pose_H_14 },
  },
  .updates = {
    { 4, pose_update_4 },
    { 10, pose_update_10 },
    { 13, pose_update_13 },
    { 14, pose_update_14 },
  },
  .Hes = {
  },
  .sets = {
  },
  .extra_routines = {
  },
};

ekf_lib_init(pose)
